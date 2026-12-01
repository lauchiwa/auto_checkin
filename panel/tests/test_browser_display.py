"""Headed browser failures should identify the missing display, without losing profiles."""
import sys
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from panel.vendor.utils import browser as br


@pytest.fixture
def launcher(monkeypatch):
    context = SimpleNamespace(close=AsyncMock(), pages=[])
    browser = SimpleNamespace(close=AsyncMock(), new_context=AsyncMock(return_value=context))
    persistent = AsyncMock(return_value=context)
    ephemeral = AsyncMock(return_value=browser)
    monkeypatch.setitem(sys.modules, 'cloakbrowser', SimpleNamespace(
        launch_persistent_context_async=persistent, launch_async=ephemeral,
    ))
    monkeypatch.setattr(br, 'get_playwright_proxy', lambda **_: None)
    monkeypatch.delenv('CHECKIN_BROWSER_PROXY', raising=False)
    return SimpleNamespace(persistent=persistent, ephemeral=ephemeral)


@pytest.fixture(params=[True, False], ids=['persistent', 'ephemeral'])
def config(request, tmp_path):
    return br.BrowserLoginSettings(
        headless=False, humanize=False, wait_timeout_ms=1000,
        profile_dir=tmp_path / 'github' / 'account', cloakbrowser_binary_path=None,
        persist_profile=request.param,
    )


async def test_missing_linux_display_fails_before_browser_or_profile(config, launcher, monkeypatch):
    monkeypatch.setattr(br.sys, 'platform', 'linux')
    monkeypatch.delenv('DISPLAY', raising=False)
    with pytest.raises(br.BrowserDisplayError, match='CHECKIN_VNC=1.*重新创建容器'):
        await br.launch_login_context(config)
    launcher.persistent.assert_not_called()
    launcher.ephemeral.assert_not_called()
    assert not config.profile_dir.parent.exists()


@pytest.mark.parametrize('platform,display,headless', [
    ('linux', None, True),
    ('linux', ':99', False),
    ('win32', None, False),
    ('darwin', None, False),
])
async def test_supported_launches_keep_requested_visibility(config, launcher, monkeypatch, platform, display, headless):
    monkeypatch.setattr(br.sys, 'platform', platform)
    monkeypatch.delenv('DISPLAY', raising=False)
    if display is not None:
        monkeypatch.setenv('DISPLAY', display)
    context = await br.launch_login_context(replace(config, headless=headless))
    await context.close()
    launch = launcher.persistent if config.persist_profile else launcher.ephemeral
    assert launch.await_args.kwargs['headless'] is headless


@pytest.mark.parametrize('message', [
    'TargetClosedError: Missing X server or $DISPLAY',
    'Looks like you launched a headed browser without having a XServer running.',
])
async def test_dead_display_is_explained_and_profile_can_retry(config, launcher, monkeypatch, message):
    monkeypatch.setenv('DISPLAY', ':99')
    launch = launcher.persistent if config.persist_profile else launcher.ephemeral
    error = RuntimeError(message)
    launch.side_effect = error
    with pytest.raises(br.BrowserDisplayError, match='/tmp/xvfb.log') as caught:
        await br.launch_login_context(config)
    assert caught.value.__cause__ is error
    assert 'TargetClosedError' not in str(caught.value)

    launch.side_effect = None
    context = await br.launch_login_context(config)
    await context.close()


async def test_unrelated_crash_keeps_original_error(config, launcher, monkeypatch):
    monkeypatch.setenv('DISPLAY', ':99')
    launch = launcher.persistent if config.persist_profile else launcher.ephemeral
    error = RuntimeError('TargetClosedError: browser killed by OOM')
    launch.side_effect = error
    with pytest.raises(RuntimeError) as caught:
        await br.launch_login_context(config)
    assert caught.value is error
