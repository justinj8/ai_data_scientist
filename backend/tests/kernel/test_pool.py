import pytest

from adsci.kernel.pool import KernelUserPool, PoolExhausted


def test_each_kernel_gets_its_own_user():
    pool = KernelUserPool(["k0", "k1"], reaper=None)
    a, b = pool.acquire(), pool.acquire()
    assert {a, b} == {"k0", "k1"}
    with pytest.raises(PoolExhausted, match="2 analysis kernels"):
        pool.acquire()
    pool.release(a)
    assert pool.acquire() == a
    pool.release("unknown")  # no-op


def test_empty_pool_means_no_sandbox():
    pool = KernelUserPool([])
    assert not pool.enabled and pool.acquire() is None


def test_stopping_a_session_kernel_returns_its_user(settings):
    from adsci.app.sessions import SessionManager

    settings.kernel_users = ["k0"]
    mgr = SessionManager(settings)
    mgr.kernel_pool.reaper = None
    s = mgr.create()
    s.kernel_user = mgr.kernel_pool.acquire()

    class FakeKernel:
        workdir = settings.data_dir / "work"

        def close_sync(self):
            pass

    s.kernel = FakeKernel()
    assert s.stop_kernel()
    assert s.kernel_user is None and mgr.kernel_pool.acquire() == "k0"


def test_release_kills_the_users_leftover_processes():
    reaped = []
    pool = KernelUserPool(["k0"], reaper=reaped.append)
    u = pool.acquire()
    pool.release(u)
    assert reaped == ["k0"]
    pool.release("unknown")
    assert reaped == ["k0"]


def test_sandboxed_kernel_env_uses_a_fresh_home(tmp_path):
    from adsci.kernel.manager import KernelSession

    k = KernelSession("s1", tmp_path / "work", internal_url="http://x", token="t", run_as="kernel0", group="kernel0")
    env = k._env()
    assert env["HOME"] == str(tmp_path / "work")
    assert env["PYTHONNOUSERSITE"] == "1"
    assert env["IPYTHONDIR"].startswith(str(tmp_path / "work"))
    assert env["MPLCONFIGDIR"].startswith(str(tmp_path / "work"))
    # Temp files stay in the session too, not in the /tmp every kernel user shares.
    assert env["TMPDIR"] == env["TEMP"] == env["TMP"] == str(tmp_path / "work" / "tmp")
    plain = KernelSession("s2", tmp_path / "w2", internal_url="http://x", token="t")._env()
    assert plain.get("HOME") != str(tmp_path / "w2")
    assert plain.get("TMPDIR") != str(tmp_path / "w2" / "tmp")


def test_sandboxed_kernel_gets_a_shared_temp_dir(tmp_path):
    import stat

    from adsci.kernel.manager import KernelSession

    k = KernelSession("s1", tmp_path / "work", internal_url="http://x", token="t", run_as="kernel0")
    k.workdir.mkdir()
    k._prepare_shared_workdir()
    for d in (k.workdir, k.tmpdir):
        assert stat.S_IMODE(d.stat().st_mode) == 0o2770


def test_failed_cleanup_is_logged_not_silent(monkeypatch, caplog):
    import subprocess

    from adsci.kernel import pool as pool_mod

    def fake_run(*a, **k):
        return subprocess.CompletedProcess(a[0], 1, b"", b"sudo: /usr/bin/pkill: command not found")

    monkeypatch.setattr(pool_mod.subprocess, "run", fake_run)
    with caplog.at_level("WARNING"):
        pool_mod.kill_user_processes("kernel0")
    assert "could not stop" in caplog.text and "command not found" in caplog.text


def test_temp_cleanup_removes_only_the_users_own_files(tmp_path):
    import os

    from adsci.kernel.tmpclean import remove_own

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("x")
    top = tmp_path / "tmp"
    (top / "left" / "deep").mkdir(parents=True)
    (top / "left" / "deep" / "data.csv").write_text("a,b")
    (top / "drop.txt").write_text("x")
    (top / "link").symlink_to(outside, target_is_directory=True)

    assert remove_own(str(top), os.getuid() + 1) == 0  # someone else's: untouched
    assert sorted(p.name for p in top.iterdir()) == ["drop.txt", "left", "link"]
    assert remove_own(str(top), os.getuid()) == 5
    assert list(top.iterdir()) == []
    assert (outside / "keep.txt").exists()  # the link went, not what it pointed to


def test_release_also_clears_the_users_temp_files(monkeypatch):
    from adsci.kernel import pool as pool_mod

    calls = []
    monkeypatch.setattr(pool_mod.subprocess, "run", lambda cmd, **k: calls.append(cmd) or
                        pool_mod.subprocess.CompletedProcess(cmd, 0, b"", b""))
    pool = pool_mod.KernelUserPool(["kernel0"])
    pool.release(pool.acquire())
    assert calls[0][-4:] == ["/usr/bin/pkill", "-KILL", "-U", "kernel0"]
    assert calls[1][:4] == ["sudo", "-n", "-u", "kernel0"]
    assert calls[1][-3:] == ["-I", "-m", "adsci.kernel.tmpclean"]


def test_failed_temp_cleanup_is_logged(monkeypatch, caplog):
    import subprocess

    from adsci.kernel import pool as pool_mod

    monkeypatch.setattr(pool_mod.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a[0], 1, b"", b"sudo: a password is required"))
    with caplog.at_level("WARNING"):
        pool_mod.clean_user_temp("kernel0")
    assert "could not clear temp files" in caplog.text and "password is required" in caplog.text


def test_release_passes_the_kernel_workdir_to_the_reaper(tmp_path):
    reaped = []
    pool = KernelUserPool(["k0"], reaper=lambda *a: reaped.append(a))
    pool.release(pool.acquire(), tmp_path)
    pool.release(pool.acquire())
    assert reaped == [("k0", tmp_path), ("k0",)]


def test_tmpclean_also_empties_home(tmp_path, monkeypatch):
    from adsci.kernel import tmpclean

    seen = []
    monkeypatch.setattr(tmpclean, "remove_own", lambda top, uid: seen.append(top) or 0)
    monkeypatch.setenv("HOME", str(tmp_path))
    tmpclean.main()
    assert seen == [*tmpclean.SHARED_TEMP, str(tmp_path)]
    seen.clear()
    monkeypatch.setenv("HOME", "/nonexistent")
    tmpclean.main()
    assert seen == list(tmpclean.SHARED_TEMP)


def test_shared_workdir_replaces_a_planted_link_without_following_it(tmp_path):
    import os
    import stat

    from adsci.kernel.manager import KernelSession, _share_dir

    work = tmp_path / "work"
    work.mkdir()
    secret = tmp_path / "data"
    secret.mkdir(mode=0o700)
    (work / "tmp").symlink_to(secret)  # what a kernel could leave behind for its next start
    KernelSession("s", work, "http://x", "t", run_as="k0", group=None)._prepare_shared_workdir()
    assert stat.S_IMODE(os.stat(secret).st_mode) == 0o700  # untouched
    assert not (work / "tmp").is_symlink() and stat.S_IMODE(os.stat(work / "tmp").st_mode) == 0o2770
    link = tmp_path / "link"
    link.symlink_to(secret)
    with pytest.raises(OSError):  # a link swapped in after the check is refused, not followed
        _share_dir(link, -1)
    assert stat.S_IMODE(os.stat(secret).st_mode) == 0o700
