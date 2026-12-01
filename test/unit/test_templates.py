import os
import pathlib
import sys

import pytest
import yaml

from tuxrun import templates


def render_dispatcher(**kwargs):
    params = {
        "dispatcher_download_dir": "/var/lib/lava/dispatcher/tmp",
        "prefix": "tuxrun-xyz",
        "dispatcher_ip": None,
        "runtime": "docker",
    }
    params.update(kwargs)
    return yaml.safe_load(
        templates.dispatchers().get_template("dispatcher.yaml.jinja2").render(**params)
    )


def render_wrapper(name, **kwargs):
    return templates.wrappers().get_template(name).render(**kwargs)


class TestDispatcher:
    def test_defaults(self):
        dispatcher = render_dispatcher()
        assert dispatcher["dispatcher_download_dir"] == "/var/lib/lava/dispatcher/tmp"
        assert dispatcher["prefix"] == "tuxrun-xyz-"
        assert "dispatcher_ip" not in dispatcher
        assert "http_url_format_string" not in dispatcher

    def test_dispatcher_ip(self):
        dispatcher = render_dispatcher(dispatcher_ip="10.0.0.1")
        assert dispatcher["dispatcher_ip"] == "10.0.0.1"

    @pytest.mark.parametrize(
        "runtime,mounts",
        [
            (
                "docker",
                [
                    ["/var/run/docker.sock", "/var/run/docker.sock", "rw"],
                    ["/tmp", "/tmp", "rw"],
                ],
            ),
            ("null", [["/tmp", "/tmp", "rw"]]),
            (
                "podman",
                [
                    ["/tmp/tuxrun-xyz/podman.sock", "/var/run/docker.sock", "rw"],
                    ["/tmp", "/tmp", "rw"],
                ],
            ),
        ],
    )
    def test_bind_mounts(self, runtime, mounts):
        dispatcher = render_dispatcher(runtime=runtime)
        assert dispatcher["test_docker_bind_mounts"] == mounts


def load_docker_wrapper(runtime, **kwargs):
    params = {
        "runtime": runtime,
        "volume": "/srv/volume/",
        "network": "tuxrun-xyz",
        "dispatcher_download_dir": "/var/lib/lava/dispatcher/tmp/",
    }
    params.update(kwargs)
    source = render_wrapper("docker.jinja2", **params)
    namespace = {"__name__": "wrapper"}
    exec(compile(source, "docker", "exec"), namespace)
    return namespace["main"]


@pytest.fixture
def execv(monkeypatch, mocker):
    monkeypatch.setattr(pathlib.Path, "exists", lambda self: True)
    return mocker.patch.object(os, "execv")


def call_wrapper(monkeypatch, main, *args):
    monkeypatch.setattr(sys, "argv", ["/usr/local/bin/docker", *args])
    main()


class TestDockerWrapper:
    @pytest.mark.parametrize("runtime", ["docker", "podman"])
    def test_valid_python(self, runtime):
        source = render_wrapper(
            "docker.jinja2",
            runtime=runtime,
            volume="/v",
            network="n",
            dispatcher_download_dir="/d",
        )
        compile(source, "docker", "exec")

    def test_docker_passthrough(self, monkeypatch, execv):
        main = load_docker_wrapper("docker")
        call_wrapper(monkeypatch, main, "ps", "-a")
        execv.assert_called_once_with("/usr/bin/docker", ["docker", "ps", "-a"])

    def test_podman_passthrough(self, monkeypatch, execv):
        main = load_docker_wrapper("podman")
        call_wrapper(monkeypatch, main, "ps")
        execv.assert_called_once_with(
            "/usr/bin/podman",
            ["podman", "--remote", "--url", "unix://run/podman/podman.sock", "ps"],
        )

    def test_docker_run_rewrites_volumes(self, monkeypatch, execv):
        main = load_docker_wrapper("docker")
        call_wrapper(
            monkeypatch,
            main,
            "run",
            "-v",
            "/var/lib/lava/dispatcher/tmp/1/foo:/foo",
            "--volume",
            "/other:/other",
            "--mount=type=bind,source=/var/lib/lava/dispatcher/tmp/1/bar,target=/bar",
            "image",
        )
        execv.assert_called_once_with(
            "/usr/bin/docker",
            [
                "docker",
                "run",
                "--log-driver=none",
                "--volume",
                "/srv/volume/1/foo:/foo",
                "--volume",
                "/other:/other",
                "--mount=type=bind,source=/srv/volume/1/bar,target=/bar",
                "image",
            ],
        )

    def test_podman_run_adds_network(self, monkeypatch, execv):
        main = load_docker_wrapper("podman")
        call_wrapper(monkeypatch, main, "run", "image")
        assert execv.call_args.args[1] == [
            "podman",
            "--remote",
            "--url",
            "unix://run/podman/podman.sock",
            "run",
            "--network",
            "tuxrun-xyz",
            "--log-driver=none",
            "image",
        ]

    def test_podman_run_keeps_explicit_network(self, monkeypatch, execv):
        main = load_docker_wrapper("podman")
        call_wrapper(monkeypatch, main, "run", "--network=host", "image")
        args = execv.call_args.args[1]
        assert "--network=host" in args
        assert "tuxrun-xyz" not in args

    def test_docker_run_no_network(self, monkeypatch, execv):
        main = load_docker_wrapper("docker")
        call_wrapper(monkeypatch, main, "run", "image")
        assert execv.call_args.args[1] == [
            "docker",
            "run",
            "--log-driver=none",
            "image",
        ]

    def test_missing_runtime(self, monkeypatch, mocker, capsys):
        monkeypatch.setattr(pathlib.Path, "exists", lambda self: False)
        execv = mocker.patch.object(os, "execv")
        main = load_docker_wrapper("docker")
        monkeypatch.setattr(sys, "argv", ["/usr/local/bin/docker", "ps"])
        assert main() == 1
        assert "Missing runtime '/usr/bin/docker'" in capsys.readouterr().err
        execv.assert_not_called()


class TestHostQemuWrapper:
    def test_render(self):
        wrapper = render_wrapper(
            "host-qemu.jinja2",
            search_path="/opt/host/lib:/opt/host/usr/lib",
            loader="/opt/host/lib64/ld-linux-x86-64.so.2",
            fw_paths="/opt/host/firmware/a -L /opt/host/firmware/b",
        )
        assert wrapper.startswith("#!/bin/sh\n")
        assert wrapper.rstrip().splitlines()[-2:] == [
            "env LD_LIBRARY_PATH=/opt/host/lib:/opt/host/usr/lib \\",
            "    /opt/host/lib64/ld-linux-x86-64.so.2 /opt/host/qemu.real"
            ' -L /opt/host/firmware/a -L /opt/host/firmware/b "$@"',
        ]
