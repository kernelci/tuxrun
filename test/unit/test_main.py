import inspect
import json
import logging
import os
import tempfile
from xml.etree import ElementTree

import pytest
import shlex
import yaml

import tuxlava.jobs  # type: ignore
import tuxrun.__main__
from tuxrun.__main__ import (
    bind_docker_shell_extra_args,
    has_docker_test_action,
    main,
    start,
)
from tuxrun.quiet import Quiet
from tuxrun.runtimes import Runtime


def touch(directory, name):
    f = directory / name
    f.touch()
    return f


@pytest.fixture
def artefacts(tmp_path):
    os.chdir(tmp_path)
    touch(tmp_path, "arm.dtb")
    touch(tmp_path, "device.yaml")
    touch(tmp_path, "definition.yaml")
    touch(tmp_path, "bios.bin")
    touch(tmp_path, "bzImage")
    touch(tmp_path, "stuff.tar.gz")
    touch(tmp_path, "morestuff.tar.gz")
    touch(tmp_path, "fvp.bin")
    touch(tmp_path, "foo.tar.xz")
    touch(tmp_path, "modules.tar")
    return tmp_path


@pytest.fixture
def run(mocker):
    return mocker.patch("tuxrun.__main__.run")


@pytest.fixture
def job(mocker):
    return mocker.patch("tuxrun.__main__.Job", wraps=tuxrun.__main__.Job)


@pytest.fixture
def tuxrun_args(monkeypatch):
    args = ["tuxrun", "--device", "qemu-armv5"]
    monkeypatch.setattr("sys.argv", args)
    return args


@pytest.fixture
def tuxrun_args_generate(monkeypatch):
    args = [
        "tuxrun",
        "--device",
        "qemu-i386",
        "--kernel",
        "https://storage.tuxboot.com/buildroot/i386/bzImage",
    ]
    monkeypatch.setattr("sys.argv", args)
    return args


@pytest.fixture
def lava_run_call(mocker):
    return mocker.patch("subprocess.Popen")


@pytest.fixture
def lava_run(lava_run_call, mocker):
    mocker.patch("tuxrun.results.Results.ret", return_value=0)
    proc = lava_run_call.return_value
    proc.wait.return_value = 0
    proc.communicate.return_value = (mocker.MagicMock(), mocker.MagicMock())
    return proc


def test_start_calls_main(monkeypatch, mocker):
    monkeypatch.setattr(tuxrun.__main__, "__name__", "__main__")
    main = mocker.patch("tuxrun.__main__.main")
    with pytest.raises(SystemExit):
        start()
    main.assert_called()


def test_main_usage(monkeypatch, capsys, run):
    monkeypatch.setattr("tuxrun.__main__.sys.argv", ["tuxrun"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    _, err = capsys.readouterr()
    assert "usage: tuxrun" in err


def test_almost_real_run(monkeypatch, tuxrun_args, lava_run, capsys):
    lava_run.stderr = [
        '{"lvl": "info", "msg": "Hello, world", "dt": "2021-04-08T18:42:25.139513"}\n'
    ]
    exitcode = main()
    assert exitcode == 0
    stdout, _ = capsys.readouterr()
    assert "Hello, world" in stdout

    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--device=qemu-x86_64",
            "--modules",
            "foo.tar.xz",
            "/usr/",
            "argh",
        ],
    )
    with pytest.raises(SystemExit):
        main()

    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--device=qemu-x86_64",
            "--overlay",
            "foo.tar.xz",
            "/usr/",
            "argh",
        ],
    )
    with pytest.raises(SystemExit):
        main()

    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--device=qemu-x86_64",
            "--shared",
            "foo.tar.xz",
            "/usr/",
            "argh",
        ],
    )
    with pytest.raises(SystemExit):
        main()

    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--device=fvp-aemva",
            "--shared",
        ],
    )
    with pytest.raises(SystemExit):
        main()


FVP_MORELLO_ARGS = [
    "--ap-romfw",
    "fvp.bin",
    "--mcp-fw",
    "fvp.bin",
    "--mcp-romfw",
    "fvp.bin",
    "--rootfs",
    "fvp.bin",
    "--scp-fw",
    "fvp.bin",
    "--scp-romfw",
    "fvp.bin",
    "--fip",
    "fvp.bin",
]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--device", "qemu-armv7", "--boot-args", 'bla"bl'],
        ["--device", "fvp-aemva", "--boot-args", 'bla"bl'],
        ["--device", "qemu-armv7", "--prompt", 'bla"bl'],
        ["--device", "fvp-aemva", "--prompt", 'bla"bl'],
        ["--device", "qemu-armv7", "--dtb", "arm.dtb"],
        ["--device", "qemu-armv7", "--tests", "kselftest-arm64"],
        ["--device", "qemu-arm64", "--modules", "modules.tar"],
        ["--kernel", "https://storage.tuxboot.com/buildroot/i386/bzImage"],
        ["--device", "fvp-aemva", "--mcp-fw", "fvp.bin"],
        ["--device", "fvp-aemva", "--modules", "modules.tar"],
        ["--device", "fvp-morello-android", "--mcp-fw", "fvp.bin"],
        ["--device", "fvp-morello-android", "--test", "multicore"],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "bionic",
            "--parameters",
            "BIONIC_TEST_TYPE=invalid",
        ],
        ["--device", "fvp-morello-android", *FVP_MORELLO_ARGS, "--tests", "lldb"],
        [
            "--device",
            "fvp-morello-busybox",
            *FVP_MORELLO_ARGS,
            "--tests",
            "libjpeg-turbo",
        ],
        ["--device", "fvp-morello-busybox", *FVP_MORELLO_ARGS, "--tests", "libpng"],
        ["--device", "fvp-morello-busybox", *FVP_MORELLO_ARGS, "--tests", "libpdfium"],
        ["--device", "fvp-morello-busybox", *FVP_MORELLO_ARGS, "--tests", "zlib"],
        ["--device", "fvp-morello-busybox", *FVP_MORELLO_ARGS, "--tests", "boringssl"],
        [
            "--device",
            "fvp-morello-busybox",
            *FVP_MORELLO_ARGS,
            "--kernel",
            "https://storage.tuxboot.com/buildroot/i386/bzImage",
        ],
        ["--device", "fvp-morello-ubuntu", *FVP_MORELLO_ARGS],
        [
            "--device",
            "fvp-morello-ubuntu",
            "--ap-romfw",
            "fvp.bin",
            "--mcp-fw",
            "fvp.bin",
            "--mcp-romfw",
            "fvp.bin",
            "--scp-fw",
            "fvp.bin",
            "--scp-romfw",
            "fvp.bin",
            "--fip",
            "fvp.bin",
            "--tests",
            "lldb",
        ],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "lldb",
            "--parameters",
            "LLDB_URL=http://example.com/lldb.tar.xz",
        ],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "libpng",
            "--parameters",
            "SYSTEM_URL=http://example.com/system.tar.xz",
        ],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "libjpeg-turbo",
            "--parameters",
            "SYSTEM_URL=http://example.com/system.tar.xz",
        ],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "libpdfium",
            "--parameters",
            "SYSTEM_URL=http://example.com/system.tar.xz",
        ],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "libpdfium",
            "--parameters",
            "PDF_URL=http://example.com/pdfium-testfiles.tar.xz",
        ],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "ltp-smoke",
        ],
        [
            "--device",
            "fvp-morello-android",
            *FVP_MORELLO_ARGS,
            "--tests",
            "kselftest",
        ],
        ["--device", "qemu-arm64", "--tests", "ltp-smoke", "ltp-smoke"],
        ["--device", "fvp-lava"],
    ],
)
def test_command_line_errors(argv, capsys, monkeypatch, mocker, artefacts):
    monkeypatch.setattr("tuxrun.__main__.sys.argv", ["tuxrun"] + argv)
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    stdout, stderr = capsys.readouterr()
    assert "usage: tuxrun" in stderr
    assert "tuxrun: error:" in stderr


def test_command_line_parameters(monkeypatch, mocker, artefacts):
    monkeypatch.setattr(
        "tuxrun.__main__.sys.argv",
        [
            "tuxrun",
            "--device",
            "fvp-morello-android",
            "--ap-romfw",
            "fvp.bin",
            "--mcp-fw",
            "fvp.bin",
            "--mcp-romfw",
            "fvp.bin",
            "--rootfs",
            "fvp.bin",
            "--scp-fw",
            "fvp.bin",
            "--scp-romfw",
            "fvp.bin",
            "--fip",
            "fvp.bin",
            "--parameters",
            "USERDATA=http://userdata.tar.xz",
        ],
    )
    run = mocker.patch("tuxrun.__main__.run", return_value=0)
    exitcode = main()
    assert exitcode == 0
    assert len(run.call_args.args) == 4
    print(run.call_args.parameters)
    assert run.call_args[0][0].parameters == {"USERDATA": "http://userdata.tar.xz"}


def test_almost_real_run_generate(tuxrun_args_generate, lava_run, capsys):
    lava_run.stderr = [
        '{"lvl": "info", "msg": "Hello, world", "dt": "2021-04-08T18:42:25.139513"}\n'
    ]
    exitcode = main()
    assert exitcode == 0
    stdout, _ = capsys.readouterr()
    assert "Hello, world" in stdout


def test_ignores_empty_line_from_lava_run_stdout(tuxrun_args, lava_run):
    lava_run.stderr = [
        '{"lvl": "info", "msg": "Hello, world", "dt": "2021-04-08T18:42:25.139513"}\n',
        "",
        '{"lvl": "info", "msg": "Hello, world", "dt": "2021-04-08T18:42:26.139513"}\n',
    ]
    exitcode = main()
    assert exitcode == 0


def test_ignores_empty_line_from_lava_run_logfile(tuxrun_args, lava_run, tmp_path):
    log = tmp_path / "log.yaml"
    tuxrun_args += ["--log-file-yaml", str(log)]
    lava_run.stderr = [
        '{"lvl": "info", "msg": "Hello, world", "dt": "2021-04-08T18:42:25.139513"}\n',
        "",
        '{"lvl": "info", "msg": "Hello, world", "dt": "2021-04-08T18:42:26.139513"}\n',
    ]
    exitcode = main()
    assert exitcode == 0
    logdata = yaml.safe_load(log.open())
    assert type(logdata[0]) is dict
    assert type(logdata[1]) is dict


def test_exit_status_is_0_on_success(tuxrun_args, lava_run):
    assert main() == 0


def test_exit_status_matches_results(tuxrun_args, lava_run, mocker):
    mocker.patch("tuxrun.results.Results.ret", return_value=1)
    assert main() == 1


def test_save_output(monkeypatch, tmp_path, run):
    monkeypatch.setattr(
        "sys.argv", ["tuxrun", "--device", "qemu-armv5", "--save-outputs"]
    )
    main()
    run.assert_called()
    options = run.call_args[0][0]
    assert (
        options.log_file
        == tmp_path / "home" / ".cache" / "tuxrun" / "tests" / "1" / "logs"
    )
    assert (
        options.log_file_html
        == tmp_path / "home" / ".cache" / "tuxrun" / "tests" / "1" / "logs.html"
    )
    assert (
        options.log_file_text
        == tmp_path / "home" / ".cache" / "tuxrun" / "tests" / "1" / "logs.txt"
    )
    assert (
        options.log_file_yaml
        == tmp_path / "home" / ".cache" / "tuxrun" / "tests" / "1" / "logs.yaml"
    )
    assert (
        options.metadata
        == tmp_path / "home" / ".cache" / "tuxrun" / "tests" / "1" / "metadata.json"
    )
    assert (
        options.results
        == tmp_path / "home" / ".cache" / "tuxrun" / "tests" / "1" / "results.json"
    )
    assert (
        tmp_path / "home" / ".cache" / "tuxrun" / "tests" / "1" / "reproducer.sh"
    ).exists()


def test_tuxbuild(get, mocker):
    from tuxlava.jobs import tuxbuild_url  # type: ignore

    data = json.dumps(
        {
            "results": {
                "artifacts": {"kernel": ["bzImage"], "modules": ["modules.tar.xz"]},
            },
            "build": {"target_arch": "x86_64"},
        }
    )
    get.side_effect = [mocker.Mock(status_code=200, text=data)]

    tux = tuxbuild_url("https://example.com")
    assert tux.kernel == "https://example.com/bzImage"
    assert tux.modules[0] == "https://example.com/modules.tar.xz"
    assert tux.target_arch == "x86_64"


def test_tuxmake_directory(tmp_path, run):
    from tuxlava.jobs import tuxmake_directory

    tuxmake_build = tmp_path / "build"
    tuxmake_build.mkdir()
    (tuxmake_build / "metadata.json").write_text(
        """
        {
            "results": {
                "artifacts": {"kernel": ["bzImage"], "modules": ["modules.tar.xz"]}
            },
            "build": {"target_arch": "x86_64"}
        }
        """
    )

    tux = tuxmake_directory(tuxmake_build)
    assert tux.kernel == f"file://{tuxmake_build}/bzImage"
    assert tux.modules[0] == f"file://{tuxmake_build}/modules.tar.xz"
    assert tux.modules[1] == "/"
    assert tux.target_arch == "x86_64"


def test_no_modules(tmp_path):
    from tuxlava.jobs import tuxmake_directory

    tuxmake_build = tmp_path / "build"
    tuxmake_build.mkdir()
    (tuxmake_build / "metadata.json").write_text(
        """
        {
            "results": {
                "artifacts": {"kernel": ["bzImage"]}
            },
            "build": {"target_arch": "x86_64"}
        }
        """
    )

    tux = tuxmake_directory(tuxmake_build)
    assert tux.modules == []


def test_invalid_tuxmake_directory(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr("sys.argv", ["tuxrun", "--tuxmake", str(tmp_path)])
    with pytest.raises(SystemExit) as exit:
        main()
        assert exit.status_code != 0
    _, err = capsys.readouterr()
    assert "metadata.json" in err


def test_modules(monkeypatch, lava_run_call, lava_run, artefacts):
    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--kernel=bzImage",
            "--device=qemu-x86_64",
            "--modules=foo.tar.xz",
        ],
    )
    assert main() == 0
    lava_run_call.assert_called()
    args = lava_run_call.call_args[0][0]
    assert f"{artefacts}/foo.tar.xz:{artefacts}/foo.tar.xz:ro" in args


def test_shared(monkeypatch, lava_run_call, lava_run, artefacts):
    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--kernel=bzImage",
            "--device=qemu-x86_64",
            "--shared",
        ],
    )
    assert main() == 0
    lava_run_call.assert_called()
    args = lava_run_call.call_args[0][0]
    assert (
        f"{artefacts}/home/.cache/tuxrun/tests/1:{artefacts}/home/.cache/tuxrun/tests/1:rw"
        in args
    )

    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--kernel=bzImage",
            "--device=qemu-x86_64",
            "--shared",
            "/home/",
        ],
    )
    assert main() == 0
    lava_run_call.assert_called()
    args = lava_run_call.call_args[0][0]
    assert "/home/:/home/:rw" in args

    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--kernel=bzImage",
            "--device=qemu-x86_64",
            "--shared",
            "/home/",
            "/mnt/home",
        ],
    )
    assert main() == 0
    lava_run_call.assert_called()
    args = lava_run_call.call_args[0][0]
    assert "/home/:/home/:rw" in args


def test_overlays(monkeypatch, lava_run_call, lava_run, artefacts):
    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--kernel=bzImage",
            "--device=qemu-x86_64",
            "--overlay=stuff.tar.gz",
            "--overlay=morestuff.tar.gz",
        ],
    )
    assert main() == 0
    lava_run_call.assert_called()
    args = lava_run_call.call_args[0][0]
    assert f"{artefacts}/stuff.tar.gz:{artefacts}/stuff.tar.gz:ro" in args
    assert f"{artefacts}/morestuff.tar.gz:{artefacts}/morestuff.tar.gz:ro" in args


def test_custom_commands(mocker, run):
    from tuxlava.jobs import Job

    cmds = ["cat /etc/hostname"]

    job = Job(kernel="bzImage", device="qemu-x86_64", commands=cmds)
    mocker.patch("tempfile.mkdtemp")
    job.initialize()
    assert len(job.tests) == 1
    assert job.tests[0].name == "commands"
    assert job.commands == " ".join(shlex.quote(s) for s in cmds)


def test_list_devices(mocker, monkeypatch, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["tuxrun", "--list-devices"],
    )
    with pytest.raises(SystemExit):
        main()
    stdout, stderr = capsys.readouterr()
    assert stderr == ""
    assert "qemu-i386" in stdout


def test_list_tests(mocker, monkeypatch, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["tuxrun", "--list-tests"],
    )
    with pytest.raises(SystemExit):
        main()
    stdout, stderr = capsys.readouterr()
    assert stderr == ""
    assert "ltp-smoke" in stdout


def test_update_cache(mocker, monkeypatch, capsys):
    monkeypatch.setattr(
        "sys.argv",
        ["tuxrun", "--update-cache"],
    )
    with pytest.raises(SystemExit):
        main()
    stdout, stderr = capsys.readouterr()
    assert (
        stdout
        == """Updating local cache:
* Rootfs:
  * avh-imx93
  * avh-rpi4b
  * fvp-aemva
  * qemu-arm64
  * qemu-arm64be
  * qemu-armv5
  * qemu-armv7
  * qemu-armv7be
  * qemu-i386
  * qemu-lava
  * qemu-m68k
  * qemu-mips32
  * qemu-mips32el
  * qemu-mips64
  * qemu-mips64el
  * qemu-ppc32
  * qemu-ppc64
  * qemu-ppc64le
  * qemu-riscv32
  * qemu-riscv64
  * qemu-s390
  * qemu-sh4
  * qemu-sparc64
  * qemu-x86_64
* Test definitions
"""
    )


def test_quiet_reaches_the_writer(tuxrun_args, lava_run, mocker):
    writer = mocker.patch("tuxrun.__main__.Writer", wraps=tuxrun.__main__.Writer)
    tuxrun_args += ["--quiet"]
    main()
    assert isinstance(writer.call_args.kwargs["quiet"], Quiet)


def test_save_results_json(tuxrun_args, lava_run, mocker, tmp_path):
    json = tmp_path / "results.json"
    tuxrun_args += [f"--results={json}"]
    main()
    assert json.read_text().strip() == "{}"


def test_save_results_junit(tuxrun_args, lava_run, mocker, tmp_path):
    junit = tmp_path / "junit.xml"
    tuxrun_args += [f"--results-junit={junit}"]
    main()
    root = ElementTree.fromstring(junit.read_text())
    assert root.tag == "testsuites"
    assert root.find("testsuite").get("name") == "lava"


def test_save_results_junit_to_stdout(
    tuxrun_args, lava_run, capsys, monkeypatch, tmp_path
):
    monkeypatch.chdir(tmp_path)
    tuxrun_args += ["--results-junit=-"]
    main()
    stdout, _ = capsys.readouterr()
    xml = stdout[stdout.index("<?xml") :]
    assert ElementTree.fromstring(xml).tag == "testsuites"
    assert not (tmp_path / "-").exists()


def test_timeouts(monkeypatch, run):
    from tuxlava.jobs import Job

    job = Job(
        device="qemu-x86_64", tests=["ltp-smoke"], timeouts={"boot": 1, "ltp-smoke": 12}
    )
    job.initialize()
    assert len(job.tests) == 1
    assert job.tests[0].name == "ltp-smoke"
    assert job.tests[0].timeout == 12
    assert job.timeouts == {"boot": 1, "ltp-smoke": 12}


# To test the qemu_binary overlay we basically fake up the responses
# for all the various readelf/ldd/qemu calls on a real system


@pytest.fixture
def tuxrun_args_qemu_overlay(monkeypatch):
    args = [
        "tuxrun",
        "--qemu-binary",
        "/usr/bin/qemu-system-aarch64",
        "--device",
        "qemu-arm64",
    ]
    monkeypatch.setattr("sys.argv", args)
    return args


fake_readelf = b"""
String dump of section '.interp':
  [     0]  /lib64/ld-linux-x86-64.so.2
"""

# a real QEMU binary links considerably more libraries
fake_ldd = b"""
        linux-vdso.so.1 (0x00007ffe29e5f000)
        libz.so.1 => /lib/x86_64-linux-gnu/libz.so.1 (0x00007f743b834000)
        libpixman-1.so.0 => /lib/x86_64-linux-gnu/libpixman-1.so.0 (0x00007f743b789000)
        libepoxy.so.0 => /lib/x86_64-linux-gnu/libepoxy.so.0 (0x00007f743b65a000)
        libcapstone.so.4 => /lib/x86_64-linux-gnu/libcapstone.so.4 (0x00007f743aff9000)
        libspice-server.so.1 => /lib/x86_64-linux-gnu/libspice-server.so.1 (0x00007f743aeca000)
        libdw.so.1 => /lib/x86_64-linux-gnu/libdw.so.1 (0x00007f743ae21000)
"""

fake_firmware_paths = b"""
/usr/share/qemu
/usr/share/seabios
/usr/lib/ipxe/qemu
"""


@pytest.fixture
def overlay_subprocess_calls(mocker):
    def my_outputs(*args, **kwargs):
        if args[0] == "readelf":
            return fake_readelf
        elif args[0] == "ldd":
            return fake_ldd
        else:
            return fake_firmware_paths

    return mocker.patch("subprocess.check_output", new=my_outputs)


def test_qemu_overlay(tuxrun_args_qemu_overlay, lava_run, overlay_subprocess_calls):
    main()


@pytest.mark.parametrize(
    "args,cnt",
    [
        ("rw", 1),
        ("rw", 2),
        ("" "'" "rw systemd.log_level=warning" "'" "", 3),
        ("r'w", 4),
        ("'rw", 5),
        ("rw'", 6),
    ],
)
def test_boot_args(monkeypatch, mocker, tmpdir, args, cnt):
    monkeypatch.setattr(
        "tuxrun.__main__.sys.argv",
        ["tuxrun", "--device", "qemu-arm64", "--boot-args"] + [args],
    )
    mocker.patch("tuxrun.__main__.Runtime.select", side_effect=SystemExit)
    mocker.patch("tuxrun.assets.__download_and_cache__", side_effect=lambda a, b: a)
    mocker.patch(
        "tuxrun.__main__.get_test_definitions", return_value="file://testdef.tar.zst"
    )
    mocker.patch("tempfile.mkdtemp", return_value=tmpdir)
    mocker.patch("shutil.rmtree")
    if cnt < 4:
        with pytest.raises(SystemExit):
            main()
    else:
        # Invalid case
        with pytest.raises(Exception):
            main()


class TestBindDockerShellExtraArgs:
    def test_device_bound_read_write_by_default(self, tmp_path):
        dev = touch(tmp_path, "i2c-3")
        runtime = Runtime.select("null")(tmp_path)
        bind_docker_shell_extra_args(runtime, [f"--device={dev}"])
        assert runtime.__bindings__ == [(str(dev), str(dev), False, True)]

    def test_device_honours_read_only_permission(self, tmp_path):
        dev = touch(tmp_path, "i2c-3")
        runtime = Runtime.select("null")(tmp_path)
        bind_docker_shell_extra_args(runtime, [f"--device={dev}:{dev}:r"])
        assert runtime.__bindings__ == [(str(dev), str(dev), True, True)]

    def test_device_read_write_permission_kept(self, tmp_path):
        dev = touch(tmp_path, "i2c-3")
        runtime = Runtime.select("null")(tmp_path)
        bind_docker_shell_extra_args(runtime, [f"--device={dev}:{dev}:rw"])
        assert runtime.__bindings__ == [(str(dev), str(dev), False, True)]

    def test_device_custom_container_path(self, tmp_path):
        dev = touch(tmp_path, "i2c-3")
        runtime = Runtime.select("null")(tmp_path)
        bind_docker_shell_extra_args(runtime, [f"--device={dev}:/dev/i2c-9"])
        assert runtime.__bindings__ == [(str(dev), "/dev/i2c-9", False, True)]

    def test_device_empty_host_path_skipped_with_warning(self, tmp_path, caplog):
        runtime = Runtime.select("null")(tmp_path)
        with caplog.at_level(logging.WARNING, logger="tuxrun"):
            bind_docker_shell_extra_args(runtime, ["--device="])
        assert runtime.__bindings__ == []
        assert "empty host path" in caplog.text

    def test_device_missing_host_path_skipped_with_warning(self, tmp_path, caplog):
        missing = tmp_path / "does-not-exist"
        runtime = Runtime.select("null")(tmp_path)
        with caplog.at_level(logging.WARNING, logger="tuxrun"):
            bind_docker_shell_extra_args(runtime, [f"--device={missing}"])
        assert runtime.__bindings__ == []
        assert "does not exist" in caplog.text

    def test_volume_read_only_still_works(self, tmp_path):
        cfg = touch(tmp_path, "config.csv")
        runtime = Runtime.select("null")(tmp_path)
        bind_docker_shell_extra_args(runtime, [f"--volume={cfg}:/etc/config.csv:ro"])
        assert runtime.__bindings__ == [(str(cfg), "/etc/config.csv", True, False)]


USBG_DEVICE_DICT = """\
{% set connection_command = 'telnet localhost 2000' %}
{% set power_on_command = 'laacli power on' %}
{% set power_off_command = 'laacli power off' %}
{% set usbg_ms_commands = {
    'enable': 'laacli usbg-ms on --filename {IMAGE}',
    'disable': 'laacli usbg-ms off',
} %}
"""


def test_downloads_reach_the_job(monkeypatch, mocker, lava_run, artefacts):
    job = mocker.patch("tuxrun.__main__.Job", wraps=tuxrun.__main__.Job)
    device_dict = artefacts / "usbg.jinja2"
    device_dict.write_text(USBG_DEVICE_DICT, encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--device",
            "usbg-bcm2711-rpi-4-b",
            "--device-dict",
            str(device_dict),
            "--runtime",
            "docker",
            "--dispatcher-download-dir",
            str(artefacts / "dispatcher"),
            "--parameters",
            "DISPATCHER_IP=10.0.0.1",
            "--firmware",
            "https://e.com/download?id=A",
            "fw.wic.xz",
            "--os",
            "https://e.com/download?id=B",
            "os.wic.xz",
            "--downloads",
            "https://e.com/download?id=C",
            "packages.tar.gz",
        ],
    )
    lava_run.stderr = []
    assert main() == 0
    assert job.call_args.kwargs["downloads"] == {
        "firmware": ("https://e.com/download?id=A", "fw.wic.xz"),
        "os": ("https://e.com/download?id=B", "os.wic.xz"),
        "packages": ("https://e.com/download?id=C", "packages.tar.gz"),
    }


def test_local_downloads_are_bound(monkeypatch, mocker, lava_run, artefacts):
    bind = mocker.patch("tuxrun.runtimes.Runtime.bind")
    device_dict = artefacts / "usbg.jinja2"
    device_dict.write_text(USBG_DEVICE_DICT, encoding="utf-8")
    firmware = artefacts / "fw.wic.xz"
    firmware.touch()
    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--device",
            "usbg-bcm2711-rpi-4-b",
            "--device-dict",
            str(device_dict),
            "--runtime",
            "docker",
            "--dispatcher-download-dir",
            str(artefacts / "dispatcher"),
            "--parameters",
            "DISPATCHER_IP=10.0.0.1",
            "--firmware",
            str(firmware),
            "--os",
            "https://e.com/os.wic.xz",
        ],
    )
    lava_run.stderr = []
    assert main() == 0
    bound = [c.args[0] for c in bind.call_args_list]
    assert str(firmware) in bound
    assert not [b for b in bound if "e.com" in str(b)]


def test_qemu_args_reach_the_job(monkeypatch, lava_run, job):
    monkeypatch.setattr(
        "sys.argv",
        ["tuxrun", "--device", "qemu-arm64", "--qemu-args=-S", "--qemu-args", "-m 2G"],
    )
    lava_run.stderr = []
    assert main() == 0
    assert job.call_args.kwargs["qemu_args"] == ["-S", "-m 2G"]


def test_qemu_args_not_passed_when_unset(monkeypatch, lava_run, job):
    monkeypatch.setattr("sys.argv", ["tuxrun", "--device", "qemu-arm64"])
    lava_run.stderr = []
    assert main() == 0
    assert "qemu_args" not in job.call_args.kwargs


BOOT_COMMAND = '{"dt": "t", "lvl": "info", "msg": "Boot command: qemu"}\n'


def gdb_argv(monkeypatch, *args):
    argv = ["tuxrun", "--runtime", "docker", "--device", "qemu-arm64"]
    monkeypatch.setattr("sys.argv", argv + list(map(str, args)))


def gdb_main(monkeypatch, lava_run, *args, lines=(BOOT_COMMAND,)):
    gdb_argv(monkeypatch, "--gdb", *args)
    lava_run.stderr = list(lines)
    assert main() == 0


def gdb_error(monkeypatch, capsys, *args):
    gdb_argv(monkeypatch, *args)
    with pytest.raises(SystemExit):
        main()
    return capsys.readouterr().err


def test_gdb_adds_the_qemu_and_boot_args(monkeypatch, lava_run, job):
    gdb_main(monkeypatch, lava_run, "--qemu-args", "-m 2G", "--boot-args", "rw")
    qemu_args = job.call_args.kwargs["qemu_args"]
    assert qemu_args[0] == "-m 2G"
    assert qemu_args[1].startswith("-S -gdb unix:path=/")
    assert qemu_args[1].endswith("/gdb.sock,server=on,wait=off")
    assert job.call_args.kwargs["boot_args"] == "rw nokaslr"


def test_gdb_binds_and_prints_the_command(
    monkeypatch, lava_run, lava_run_call, tmp_path, caplog, elf
):
    vmlinux = elf(183, 64, "little")
    src = tmp_path / "linux"
    src.mkdir()
    gdb_main(monkeypatch, lava_run, "--vmlinux", vmlinux, "--kernel-src", src)
    args = lava_run_call.call_args.args[0]
    assert f"{vmlinux}:/tuxrun/vmlinux:ro" in args
    assert f"{src}:/tuxrun/src:ro" in args
    assert "docker exec -it tuxrun-" in caplog.text
    assert "gdb-multiarch -q /tuxrun/vmlinux -x /" in caplog.text
    assert "/gdb.py" in caplog.text


def test_gdb_command_waits_for_qemu(monkeypatch, lava_run, caplog):
    gdb_main(monkeypatch, lava_run, lines=())
    assert "gdb-multiarch" not in caplog.text


def test_gdb_command_on_every_boot(monkeypatch, lava_run, caplog):
    gdb_main(monkeypatch, lava_run, lines=(BOOT_COMMAND, BOOT_COMMAND))
    assert caplog.text.count("gdb-multiarch") == 2


def test_gdb_vmlinux_can_be_the_kernel(monkeypatch, lava_run, lava_run_call, elf):
    vmlinux = elf(8, 32, "big")
    gdb_main(
        monkeypatch,
        lava_run,
        "--device",
        "qemu-mips32",
        "--kernel",
        vmlinux,
        "--vmlinux",
        vmlinux,
    )
    args = lava_run_call.call_args.args[0]
    assert args.count(f"{vmlinux}:{vmlinux}:ro") == 1


def test_gdb_needs_a_device(monkeypatch, capsys, run):
    monkeypatch.setattr("sys.argv", ["tuxrun", "--tuxbuild", "https://x/", "--gdb"])
    with pytest.raises(SystemExit):
        main()
    assert "argument --gdb needs --device" in capsys.readouterr().err


def test_gdb_unknown_device_dict_device(monkeypatch, capsys, run, tmp_path):
    device_dict = tmp_path / "board.jinja2"
    device_dict.touch()
    argv = ["tuxrun", "--device-dict", str(device_dict), "--device", "my-board"]
    argv += ["--parameters", "DISPATCHER_IP=10.0.0.1", "--gdb"]
    monkeypatch.setattr("sys.argv", argv)
    with pytest.raises(SystemExit):
        main()
    assert "tuxrun: error:" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["x" * 100, "a,b", "a b"])
def test_gdb_bad_tmpdir(monkeypatch, capsys, lava_run, tmp_path, name):
    (tmp_path / name).mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / name))
    err = gdb_error(monkeypatch, capsys, "--gdb")
    assert "argument --gdb: bad TMPDIR for qemu" in err


def test_gdb_vmlinux_for_another_arch(monkeypatch, capsys, run, elf):
    err = gdb_error(monkeypatch, capsys, "--gdb", "--vmlinux", elf(62, 64, "little"))
    assert "argument --vmlinux: built for x86_64, not arm64" in err


@pytest.mark.parametrize(
    "args,error",
    [
        (["--vmlinux", "."], "arguments --vmlinux and --kernel-src need --gdb"),
        (["--kernel-src", "."], "arguments --vmlinux and --kernel-src need --gdb"),
        (["--gdb", "--kernel-src", "."], "argument --kernel-src needs --vmlinux"),
        (["--gdb", "--vmlinux", "missing"], "missing no such file or directory"),
        (
            ["--gdb", "--qemu-image", "img"],
            "--gdb cannot be combined with --qemu-image",
        ),
        (["--gdb", "--device", "fvp-aemva"], "--gdb is only valid for qemu devices"),
    ],
)
def test_gdb_invalid_options(monkeypatch, capsys, run, args, error):
    assert error in gdb_error(monkeypatch, capsys, *args)


TEST_YAML = """\
- test:
    timeout:
      minutes: 7
    definitions:
    - repository:
        metadata:
          format: Lava-Test Test Definition 1.0
          name: oeqa
          description: "pasted by --test-yaml"
          os:
          - linux-any
          scope:
          - functional
        run:
          steps:
          - echo hello
      from: inline
      path: oeqa
      name: oeqa
"""


@pytest.mark.skipif(
    "test_yaml" not in inspect.signature(tuxlava.jobs.Job).parameters,
    reason="this tuxlava has no test_yaml",
)
def test_test_yaml_reaches_the_job(monkeypatch, mocker, lava_run, artefacts):
    # tuxlava pastes the file into the job, so tuxrun only has to forward it.
    job = mocker.patch(
        "tuxrun.__main__.Job", autospec=True, side_effect=tuxrun.__main__.Job
    )
    paste = artefacts / "oeqa.yaml"
    paste.write_text(TEST_YAML, encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        [
            "tuxrun",
            "--device",
            "qemu-armv5",
            "--test-yaml",
            str(paste),
        ],
    )
    lava_run.stderr = []
    assert main() == 0
    assert job.call_args.kwargs["test_yaml"] == [f"file://{paste}"]


@pytest.mark.skipif(
    "test_yaml" not in inspect.signature(tuxlava.jobs.Job).parameters,
    reason="this tuxlava has no test_yaml",
)
@pytest.mark.parametrize("docker", [True, False])
def test_docker_test_action_starts_pre_run(
    monkeypatch, mocker, lava_run, artefacts, docker
):
    pre_run = mocker.patch("tuxrun.runtimes.PodmanRuntime.pre_run")
    paste = artefacts / "oeqa.yaml"
    text = TEST_YAML
    if docker:
        text = text.replace(
            "    definitions:\n", "    docker:\n      image: debian\n    definitions:\n"
        )
    paste.write_text(text, encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv",
        ["tuxrun", "--device", "qemu-armv5", "--test-yaml", str(paste)],
    )
    lava_run.stderr = []
    assert main() == 0
    assert pre_run.called is docker


@pytest.mark.parametrize(
    "job_definition,expected",
    [
        ({"actions": [{"test": {"docker": {"image": "debian"}}}]}, True),
        ({"actions": [{"test": {"definitions": []}}]}, False),
        (
            {
                "actions": [
                    {"test": {"definitions": []}},
                    {"test": {"docker": {"image": "debian"}}},
                ]
            },
            True,
        ),
        ({"actions": [{"test": None}]}, False),
        ({"actions": [{"test": "docker"}]}, False),
        ({"actions": ["docker"]}, False),
        ({"actions": None}, False),
        ({}, False),
    ],
)
def test_has_docker_test_action(job_definition, expected):
    assert has_docker_test_action(job_definition) is expected


def test_job_gets_no_test_yaml_without_the_option(monkeypatch, mocker, lava_run):
    job = mocker.patch("tuxrun.__main__.Job", wraps=tuxrun.__main__.Job)
    monkeypatch.setattr("sys.argv", ["tuxrun", "--device", "qemu-armv5"])
    lava_run.stderr = []
    assert main() == 0
    assert "test_yaml" not in job.call_args.kwargs


def test_test_yaml_with_a_tuxlava_without_it(monkeypatch, mocker, capsys, artefacts):
    class OldJob:
        def __init__(self, **kwargs):
            pass

    mocker.patch("tuxrun.__main__.Job", OldJob)
    paste = artefacts / "oeqa.yaml"
    paste.write_text(TEST_YAML, encoding="utf-8")
    monkeypatch.setattr(
        "sys.argv", ["tuxrun", "--device", "qemu-armv5", "--test-yaml", str(paste)]
    )
    with pytest.raises(SystemExit):
        main()
    assert "--test-yaml needs a newer tuxlava" in capsys.readouterr().err
