"""Expanded verified owner-native interfaces (uv 0.13+, brew, simctl) and toolchain store protection."""

from jev_clean.infrastructure import owner_tools


def test_uv_013_help_wording_offers_owner_prune_operation(tmp_path):
    root = tmp_path / "uv-cache"
    root.mkdir()

    def run(argv):
        if argv[1:] == ["cache", "dir"]:
            return 0, str(root) + "\n", ""
        if argv[1:] == ["cache", "prune", "--help"]:
            return 0, "Prune dangling cache entries and cached environments\nUsage: uv cache prune", ""
        return 1, "", "unsupported"

    rows = owner_tools.owner_observations({"uv": "/installed/uv"}, run=run, active=lambda _: False)
    assert len(rows) == 1
    assert rows[0]["owner"] == "uv"
    assert rows[0]["argv"] == ["/installed/uv", "cache", "prune"]
    assert rows[0]["path"] == str(root)


def test_brew_cleanup_is_observed_as_non_force_owner_operation(tmp_path):
    cache = tmp_path / "Library/Caches/Homebrew"
    cache.mkdir(parents=True)
    calls = []

    def run(argv):
        calls.append(argv)
        if argv[1:] == ["--cache"]:
            return 0, str(cache) + "\n", ""
        if argv[1:] == ["cleanup", "--help"]:
            return (
                0,
                "Usage: brew cleanup [options]\nRemove stale lock files and outdated downloads for all formulae and casks",
                "",
            )
        return 1, "", "unsupported"

    rows = owner_tools.owner_observations({"brew": "/opt/homebrew/bin/brew"}, run=run, active=lambda _: False)
    assert len(rows) == 1
    assert rows[0]["owner"] == "brew"
    assert rows[0]["argv"] == ["/opt/homebrew/bin/brew", "cleanup"]
    assert rows[0]["display_action"] == "cleanup"
    assert rows[0]["path"] == str(cache)
    assert "--prune=all" not in rows[0]["argv"] and "-s" not in rows[0]["argv"]
    assert all(c[1:] != ["cleanup"] for c in calls)


def test_simctl_unavailable_device_cleanup_is_observed_without_touching_available_devices(tmp_path):
    devices = tmp_path / "Library/Developer/CoreSimulator/Devices"
    devices.mkdir(parents=True)
    calls = []

    def run(argv):
        calls.append(argv)
        if argv[1:] == ["simctl", "help", "delete"]:
            return (
                0,
                "",
                "Usage: simctl delete <device> | unavailable | unused-default | all\n"
                "Specifying unavailable will delete devices that are not supported by the current Xcode SDK.",
            )
        return 1, "", "unsupported"

    rows = owner_tools.owner_observations(
        {"simctl": "/usr/bin/xcrun"},
        run=run,
        active=lambda _: False,
        home=tmp_path,
    )
    assert len(rows) == 1
    assert rows[0]["owner"] == "simctl"
    assert rows[0]["argv"] == ["/usr/bin/xcrun", "simctl", "delete", "unavailable"]
    assert rows[0]["display_action"] == "simctl delete unavailable"
    assert rows[0]["path"] == str(devices)
    assert "all" not in rows[0]["argv"]
    assert all(c[1:] != ["simctl", "delete", "unavailable"] for c in calls)


def test_simctl_detects_active_simulator_and_xcodebuild_processes():
    ps_out = "100 1 /Applications/Xcode.app/Contents/Developer/Applications/Simulator.app/Contents/MacOS/Simulator Simulator\n"
    assert owner_tools.process_conflict("simctl", ps_out, current_pid=999) is True
    ps_idle = "100 1 /bin/zsh -zsh\n"
    assert owner_tools.process_conflict("simctl", ps_idle, current_pid=999) is False


def test_brew_detects_active_ruby_brew_rb_process():
    ps_out = (
        "500 1 /opt/homebrew/Li /opt/homebrew/Library/Homebrew/vendor/portable-ruby/current/bin/ruby "
        "-W1 -- /opt/homebrew/Library/Homebrew/brew.rb install foo\n"
    )
    assert owner_tools.process_conflict("brew", ps_out, current_pid=999) is True


def test_readonly_run_drops_to_sudo_operator_for_owner_tools_under_root(monkeypatch):
    seen = []
    monkeypatch.setattr(owner_tools.os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", "alice")

    class Done:
        returncode = 0
        stdout = "ok"
        stderr = ""

    def fake_run(argv, **kw):
        seen.append(argv)
        return Done()

    monkeypatch.setattr(owner_tools.subprocess, "run", fake_run)
    owner_tools.readonly_run(["/opt/homebrew/bin/brew", "cleanup", "--help"])
    owner_tools.readonly_run(["/bin/ps", "-axo", "pid,ppid,comm,args"])
    assert seen[0] == [
        "/usr/bin/sudo",
        "-u",
        "alice",
        "-H",
        "--",
        "/opt/homebrew/bin/brew",
        "cleanup",
        "--help",
    ]
    assert seen[1] == ["/bin/ps", "-axo", "pid,ppid,comm,args"]


def test_toolchain_env_tilde_fallback_and_root_home_refusal(tmp_path, monkeypatch):
    cargo_home = tmp_path / ".cargo"
    cargo_home.mkdir()
    gradle_custom = tmp_path / "custom-gradle"
    gradle_custom.mkdir()

    # Relative or root/home env vars must never drop protection or block all of HOME!
    monkeypatch.setenv("CARGO_HOME", str(tmp_path))
    monkeypatch.setenv("GRADLE_USER_HOME", "~/custom-gradle")
    found = owner_tools.managed_stores(
        {"cargo": "/installed/cargo", "gradle": "/installed/gradle"},
        run=lambda _: (1, "", "unused"),
        home=tmp_path,
    )
    assert set(found) == {cargo_home, gradle_custom}

    # Unusable relative env falls back to default ~/.cargo instead of dropping protection.
    monkeypatch.setenv("CARGO_HOME", ".cargo")
    found_rel = owner_tools.managed_stores(
        {"cargo": "/installed/cargo"},
        run=lambda _: (1, "", "unused"),
        home=tmp_path,
    )
    assert found_rel == [cargo_home]


def test_cargo_and_gradle_homes_are_protected_managed_stores_when_installed(tmp_path, monkeypatch):
    cargo_home = tmp_path / ".cargo"
    gradle_home = tmp_path / ".gradle"
    cargo_home.mkdir()
    gradle_home.mkdir()
    monkeypatch.delenv("CARGO_HOME", raising=False)
    monkeypatch.delenv("GRADLE_USER_HOME", raising=False)

    found = owner_tools.managed_stores(
        {"cargo": "/installed/cargo", "gradle": "/installed/gradle"},
        run=lambda _: (1, "", "unused"),
        home=tmp_path,
    )
    assert set(found) == {cargo_home, gradle_home}
    # Neither cargo nor gradle offers an arbitrary global destructive owner_prune command.
    assert (
        owner_tools.owner_observations(
            {"cargo": "/installed/cargo", "gradle": "/installed/gradle"},
            run=lambda _: (1, "", "unused"),
            active=lambda _: False,
            home=tmp_path,
        )
        == []
    )


def test_action_label_renders_canonical_command_without_duplicate_subcommand():
    assert owner_tools.action_label("simctl") == "xcrun simctl delete unavailable"
    assert owner_tools.action_label("uv") == "uv cache prune"
    assert owner_tools.action_label("brew") == "brew cleanup"
    assert owner_tools.action_label("pip") == "pip cache purge"
    assert owner_tools.action_label("unknown") == "unknown owner cleanup"
