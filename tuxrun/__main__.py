#!/usr/bin/python3
# vim: set ts=4
#
# Copyright 2021-present Linaro Limited
#
# SPDX-License-Identifier: MIT

import argcomplete
import contextlib
import inspect
import ipaddress
import json
import logging
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from os.path import commonprefix
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

sys.path.append("/usr/share/tuxlava")

from tuxrun import templates  # noqa: E402
from tuxrun.argparse import filter_artefacts, pathurlnone, setup_parser  # noqa: E402
from tuxrun.assets import get_rootfs, get_test_definitions, get_vmlinux  # noqa: E402
from tuxrun.exceptions import InvalidArgument  # noqa: E402
from tuxrun.gdb import (  # noqa: E402
    attach_message,
    check_vmlinux,
    gdb_command,
    gdb_script,
)
from tuxrun.quiet import Quiet  # noqa: E402
from tuxrun.results import Results  # noqa: E402
from tuxrun.runtimes import Runtime  # noqa: E402
from tuxrun.templates import wrappers  # noqa: E402
from tuxrun.utils import (  # noqa: E402
    ProgressIndicator,
    get_new_output_dir,
    mask_secrets,
    notify,
    save_reproducer,
    DEFAULT_DISPATCHER_DOWNLOAD_DIR,
)
from tuxrun.writer import Writer  # noqa: E402
from tuxrun.yaml import yaml_load  # noqa: E402

from tuxlava.devices import Device  # type: ignore  # noqa: E402
from tuxlava.devices.qemu import QemuDevice  # type: ignore  # noqa: E402
from tuxlava.jobs import Job  # type: ignore  # noqa: E402
from tuxlava.exceptions import TuxLavaException  # type: ignore # noqa: E402

###########
# GLobals #
###########
LOG = logging.getLogger("tuxrun")


###########
# Helpers #
###########
def overlay_qemu(qemu_binary, tmpdir, runtime):
    """
    Overlay an external QEMU into the container, taking care to also
    include the libraries needed and the environment tweaks.
    """

    # we want to collect a unique set() of paths
    host_lib_paths = set()

    # work out the loader
    interp = subprocess.check_output(["readelf", "-p", ".interp", qemu_binary]).decode(
        "utf-8"
    )

    search = re.search(r"(\/\S+)", interp)
    if search and search.group(1):
        loader = Path(search.group(1)).resolve().absolute()
        if loader:
            host_lib_paths.add(loader.parents[0])

    ldd_re = re.compile(r"(?:\S+ \=\> )(\S*) \(:?0x[0-9a-f]+\)")
    try:
        ldd_output = subprocess.check_output(["ldd", qemu_binary]).decode("utf-8")
        for line in ldd_output.split("\n"):
            search = ldd_re.search(line)
            if search and search.group(1):
                lib = Path(search.group(1))
                if lib.parents[0].absolute():
                    host_lib_paths.add(lib.parents[0])
                else:
                    print(f"skipping {lib.parents[0]}")
    except subprocess.CalledProcessError:
        print(f"{qemu_binary} had no associated libraries (static build?)")

    # only unique
    dest_lib_search = []

    for hl in host_lib_paths:
        dst_lib = Path("/opt/host/", hl.relative_to("/"))
        runtime.bind(hl, dst=dst_lib, ro=True)
        dest_lib_search.append(dst_lib)

    # Also account for firmware
    firmware = subprocess.check_output([qemu_binary, "-L", "help"]).decode("utf-8")
    fw_dirs = [
        Path(p)
        for p in firmware.split("\n")
        if Path(p).exists() and Path(p).is_absolute()
    ]

    # The search path can point to a directory of symlinks to the real
    # firmware so we need to resolve the path of each file in the
    # search path to find the real set of directories we need
    unique_fw_dirs = set()
    for d in fw_dirs:
        for f in d.glob("*"):
            if f.exists() and f.is_file():
                unique_fw_dirs.add(f.resolve().parent)

    common_prefix = commonprefix([str(p) for p in unique_fw_dirs])
    dest_fw_search = []

    for p in unique_fw_dirs:
        fw_path = p.relative_to(common_prefix)
        cont_fw_path = Path("/opt/host/firmware", fw_path)
        runtime.bind(p, cont_fw_path, ro=True)
        dest_fw_search.append(cont_fw_path)

    # write out a wrapper to call QEMU with the appropriate setting
    # of search_path.
    search_path = ":".join(map(str, dest_lib_search))
    fw_paths = " -L ".join(map(str, dest_fw_search))
    loader = Path("/opt/host/", loader.relative_to("/"))
    # Render and bind the docker wrapper
    wrap = (
        wrappers()
        .get_template("host-qemu.jinja2")
        .render(search_path=search_path, loader=loader, fw_paths=fw_paths)
    )
    LOG.debug("overlay_qemu wrapper")
    LOG.debug(wrap)
    basename = qemu_binary.name
    (tmpdir / f"{basename}").write_text(wrap, encoding="utf-8")
    (tmpdir / f"{basename}").chmod(0o755)

    # Substitute the container's binary with host's wrapper
    runtime.bind(Path(tmpdir, basename), Path("/usr/bin/", basename), ro=True)

    # Finally map QEMU itself where the wrapper can find it
    dest_path = Path("/opt/host/qemu.real")
    runtime.bind(qemu_binary, dst=dest_path, ro=True)


def run_hooks(hooks, cwd):
    if not hooks:
        return 0
    for hook in hooks:
        try:
            print(hook)
            subprocess.check_call(["sh", "-c", hook], cwd=str(cwd))
        except subprocess.CalledProcessError as e:
            sys.stderr.write(f"hook `{hook}` failed with exit code {e.returncode}\n")
            return 2
    return 0


def run_hacking_sesson(definition, case, test):
    if definition == "hacking-session" and case == "tmate" and "reference" in test:
        if sys.stdout.isatty():
            subprocess.Popen(
                [
                    "xterm",
                    "-e",
                    "bash",
                    "-c",
                    f"ssh {test['reference']}",
                ]
            )


def bind_docker_shell_extra_args(runtime, extra_args):
    """Bind the volumes and devices declared in a device dict's
    docker_shell_extra_arguments onto the runtime."""
    for arg in extra_args:
        if arg.startswith("--volume="):
            volume_spec = arg[len("--volume=") :]
            parts = volume_spec.split(":")
            if len(parts) >= 2:
                host_path = Path(parts[0])
                container_path = Path(parts[1])
                ro = len(parts) > 2 and parts[2] == "ro"
                if host_path.exists():
                    runtime.bind(host_path, container_path, ro=ro)
        elif arg.startswith("--device="):
            device_spec = arg[len("--device=") :]
            parts = device_spec.split(":")
            if not parts[0]:
                LOG.warning("Ignoring --device with empty host path: %r", arg)
                continue
            host_path = Path(parts[0])
            container_path = (
                Path(parts[1]) if len(parts) > 1 and parts[1] else host_path
            )
            # docker --device permissions are r/w/m; treat a bare "r" as
            # read-only and anything else (rw, rwm, unset) as read-write, so we
            # never grant more access than the device dict asked for.
            ro = len(parts) > 2 and parts[2] == "r"
            if host_path.exists():
                runtime.bind(host_path, container_path, ro=ro, device=True)
            else:
                LOG.warning("Ignoring --device %s: host path does not exist", host_path)


def has_docker_test_action(job_definition) -> bool:
    actions = job_definition.get("actions")
    if not isinstance(actions, list):
        return False
    return any(
        isinstance(action, dict)
        and isinstance(action.get("test"), dict)
        and "docker" in action["test"]
        for action in actions
    )


##############
# Entrypoint #
##############
def run(options, tmpdir: Path, cache_dir: Optional[Path], artefacts: dict) -> int:
    qemu_args = options.qemu_args or []
    boot_args = options.boot_args
    gdb_socket = tmpdir / "gdb.sock"
    if options.gdb:
        if len(str(gdb_socket)) > 107 or re.search(r"[,\s]", str(gdb_socket)):
            raise InvalidArgument(f"argument --gdb: bad TMPDIR for qemu: {tmpdir}")
        qemu_args = qemu_args + [f"-S -gdb unix:path={gdb_socket},server=on,wait=off"]
        boot_args = " ".join(filter(None, [boot_args, "nokaslr"]))

    def_arguments = {
        "ap_romfw": options.ap_romfw,
        "bios": options.bios,
        "bl1": options.bl1,
        "boot_args": boot_args,
        "cache_dir": cache_dir,
        "commands": options.commands,
        "device": options.device,
        "dtb": options.dtb,
        "enable_kvm": options.enable_kvm,
        "enable_trustzone": options.enable_trustzone,
        "enable_cca": options.enable_cca,
        "enable_network": options.enable_network,
        "fip": options.fip,
        "job_definition": options.job_definition,
        "kernel": options.kernel,
        "device_dict": options.device_dict,
        "mcp_fw": options.mcp_fw,
        "mcp_romfw": options.mcp_romfw,
        "downloads": options.downloads,
        "modules": options.modules,
        "overlays": options.overlays,
        "pflash": options.pflash,
        "parameters": options.parameters,
        "prompt": options.prompt,
        "qemu_image": options.qemu_image,
        "qemu_binary": options.qemu_binary,
        "rootfs": options.rootfs,
        "rootfs_partition": options.partition,
        "scp_fw": options.scp_fw,
        "scp_romfw": options.scp_romfw,
        "secrets": options.secrets,
        "shared": options.shared,
        "shell": options.shell,
        "ssh_host": options.ssh_host,
        "ssh_identity_file": options.ssh_identity_file,
        "ssh_prompt": options.ssh_prompt,
        "ssh_port": options.ssh_port,
        "ssh_user": options.ssh_user,
        "tests": options.tests,
        "timeouts": options.timeouts,
        "tmpdir": tmpdir,
        "tuxbuild": options.tuxbuild,
        "tuxmake": options.tuxmake,
        "uefi": options.uefi,
    }
    if qemu_args:
        def_arguments["qemu_args"] = qemu_args
    if options.test_yaml:
        if "test_yaml" not in inspect.signature(Job).parameters:
            raise TuxLavaException("--test-yaml needs a newer tuxlava")
        def_arguments["test_yaml"] = options.test_yaml
    job = Job(**def_arguments)
    job.initialize()
    # Copy extra assets already collected by TuxLAVA
    # TuxLAVA also collects extra assets from device during job.initialize()
    extra_assets = job.extra_assets.copy()

    # Handle rootfs and test definitions separately
    if job.device.flag_cache_rootfs:
        job.rootfs = pathurlnone(
            get_rootfs(
                job.device,
                job.rootfs,
                ProgressIndicator.get("Downloading root filesystem"),
            )
        )

    test_definitions = None
    if any(t.need_test_definition for t in job.tests):
        test_definitions = get_test_definitions(
            options.test_definitions,
            ProgressIndicator.get("Downloading test definitions"),
        )
        job.test_definitions = test_definitions
        extra_assets.append(test_definitions)

    definition = job.render()
    LOG.debug("job definition")
    LOG.debug(definition)

    job_definition = yaml_load(definition)
    job_timeout = (job_definition["timeouts"]["job"]["minutes"] + 1) * 60
    context = job_definition.get("context", {})
    if options.fvp_ubl_license:
        context["fvp_ubl_license"] = options.fvp_ubl_license

    device_dict = job.device.device_dict(context, d_dict_config=job.d_dict_config)
    LOG.debug("device dictionary")
    LOG.debug(device_dict)

    (tmpdir / "definition.yaml").write_text(definition, encoding="utf-8")
    (tmpdir / "device.yaml").write_text(device_dict, encoding="utf-8")

    (tmpdir / "dispatcher").mkdir()
    raw_ip = options.parameters.get("DISPATCHER_IP")
    dispatcher_ip = normalize_ip(raw_ip) if raw_ip else None
    dispatcher = (
        templates.dispatchers()
        .get_template("dispatcher.yaml.jinja2")
        .render(
            dispatcher_download_dir=options.dispatcher_download_dir,
            prefix=tmpdir.name,
            dispatcher_ip=dispatcher_ip,
            runtime=options.runtime,
        )
    )
    LOG.debug("dispatcher config")
    LOG.debug(dispatcher)
    (tmpdir / "dispatcher.yaml").write_text(dispatcher, encoding="utf-8")

    # Use a container runtime
    runtime = Runtime.select(options.runtime)(options.dispatcher_download_dir)
    runtime.name(tmpdir.name)
    runtime.image(options.image)
    if options.pull:
        runtime.pull()
    runtime.qemu_image = options.qemu_image

    runtime.bind(tmpdir)
    for path in (
        [
            job.ap_romfw,
            job.bios,
            job.bl1,
            job.dtb,
            job.fip,
            job.kernel,
            job.mcp_fw,
            job.mcp_romfw,
            job.rootfs,
            job.scp_fw,
            job.scp_romfw,
            job.ssh_identity_file,
            job.uefi,
        ]
        + list(job.pflash)
        + [url for url, _ in job.downloads.values()]
        + extra_assets
    ):
        ro = True
        if isinstance(path, tuple):
            path, ro = path
        if not path:
            continue
        if urlparse(path).scheme == "file":
            runtime.bind(path[7:], ro=ro)

    if job.qemu_binary:
        overlay_qemu(job.qemu_binary, tmpdir, runtime)

    gdb = None
    if options.gdb:
        vmlinux, src = options.vmlinux, options.kernel_src
        if runtime.container:
            if vmlinux:
                runtime.bind(vmlinux, "/tuxrun/vmlinux", ro=True)
                vmlinux = "/tuxrun/vmlinux"
            if src:
                runtime.bind(src, "/tuxrun/src", ro=True)
                src = "/tuxrun/src"
        script = tmpdir / "gdb.py"
        script.write_text(gdb_script(gdb_socket, src), encoding="utf-8")
        gdb = gdb_command(runtime, tmpdir.name, vmlinux, script)

    if options.device_dict:
        runtime.use_host_network()
        runtime.skip_http_server()
        if job.d_dict_config:
            extra_args = job.d_dict_config.get("docker_shell_extra_arguments", [])
            bind_docker_shell_extra_args(runtime, extra_args)
        control_binaries_param = options.parameters.get("DEVICE_CONTROL_BINARIES", "")
        control_binaries = (
            control_binaries_param.split(",") if control_binaries_param else []
        )
        for path in control_binaries:
            path = path.strip()
            if path and Path(path).exists():
                runtime.bind(Path(path), Path(path), ro=True)

    # Forward the signal to the runtime
    def handler(*_):
        LOG.debug("Signal received")
        runtime.kill()

    signal.signal(signal.SIGHUP, handler)
    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGQUIT, handler)
    signal.signal(signal.SIGTERM, handler)
    signal.signal(signal.SIGUSR1, handler)
    signal.signal(signal.SIGUSR2, handler)

    # Set the overall timeout
    signal.signal(signal.SIGALRM, handler)
    LOG.debug("Job timeout %ds", job_timeout)
    signal.alarm(job_timeout)

    # Start the pre_run command
    if (
        job.device.flag_use_pre_run_cmd
        or job.qemu_image
        or options.device_dict
        or has_docker_test_action(job_definition)
    ):
        LOG.debug("Pre run command")
        if options.device_dict:
            options.dispatcher_download_dir.mkdir(parents=True, exist_ok=True)
            runtime.bind(options.dispatcher_download_dir, Path("/srv/tftp"))
            runtime.bind(
                options.dispatcher_download_dir, options.dispatcher_download_dir
            )
            volume = options.dispatcher_download_dir
        else:
            runtime.bind(tmpdir / "dispatcher" / "tmp", options.dispatcher_download_dir)
            (tmpdir / "dispatcher" / "tmp").mkdir()
            volume = tmpdir / "dispatcher" / "tmp"
        runtime.pre_run(tmpdir, volume=volume)

    # Build the lava-run arguments list
    args = [
        "lava-run",
        "--device",
        str(tmpdir / "device.yaml"),
        "--dispatcher",
        str(tmpdir / "dispatcher.yaml"),
        "--job-id",
        "1",
        "--output-dir",
        "output",
        str(tmpdir / "definition.yaml"),
    ]

    if options.dispatcher_download_dir != Path(DEFAULT_DISPATCHER_DOWNLOAD_DIR):
        args.append("--skip-sudo-warning")

    results = Results(job.tests, artefacts)
    hacking_session = bool("hacking-session" in t.name for t in job.tests)
    # Start the writer (stdout or log-file)
    with Writer(
        options.log_file,
        options.log_file_html,
        options.log_file_text,
        options.log_file_yaml,
        quiet=Quiet(job_definition) if options.quiet else None,
    ) as writer:
        # Start the runtime
        with runtime.run(args):
            for line in runtime.lines():
                writer.write(line)
                if gdb and "Boot command:" in line:
                    LOG.info(attach_message(gdb))
                res = results.parse(line)
                # Start an xterm if an hacking session url is available
                if hacking_session and res:
                    run_hacking_sesson(*res)

    runtime.post_run()
    if options.results:
        if str(options.results) == "-":
            sys.stdout.write(json.dumps(results.data) + "\n")
        else:
            options.results.write_text(json.dumps(results.data))
    if options.results_junit:
        if str(options.results_junit) == "-":
            sys.stdout.write(results.junit() + "\n")
        else:
            options.results_junit.write_text(results.junit(), encoding="utf-8")
    if options.metadata:
        if str(options.metadata) == "-":
            sys.stdout.write(json.dumps(results.metadata) + "\n")
        else:
            options.metadata.write_text(json.dumps(results.metadata))

    if options.lava_definition and cache_dir:
        (cache_dir / "definition.yaml").write_text(
            mask_secrets(definition), encoding="utf-8"
        )

    notify(job_definition.get("notify", {}))

    # Run results-hooks only if everything was successful
    if cache_dir:
        print(f"TuxRun outputs saved to {cache_dir}")
    return max([runtime.ret(), results.ret()]) or run_hooks(
        options.results_hooks, cache_dir
    )


def normalize_ip(value):
    try:
        return str(ipaddress.ip_address(value))
    except (ValueError, TypeError):
        raise ValueError(f"Invalid IP address: {value!r}")


def setup_gdb(parser, options):
    if not options.gdb:
        if options.vmlinux or options.kernel_src:
            parser.error("arguments --vmlinux and --kernel-src need --gdb")
        return
    if not options.device:
        parser.error("argument --gdb needs --device")
    try:
        device = Device.select(options.device)
    except TuxLavaException as exc:
        parser.error(str(exc))
    if not issubclass(device, QemuDevice):
        parser.error("argument --gdb is only valid for qemu devices")
    if options.qemu_image:
        parser.error("argument --gdb cannot be combined with --qemu-image")
    if options.kernel_src:
        if not options.vmlinux:
            parser.error("argument --kernel-src needs --vmlinux")
        if not options.kernel_src.is_dir():
            parser.error(
                f"argument --kernel-src: no such directory '{options.kernel_src}'"
            )
        options.kernel_src = options.kernel_src.resolve()
    if options.vmlinux:
        try:
            options.vmlinux = get_vmlinux(
                options.vmlinux, ProgressIndicator.get("Downloading vmlinux")
            )
            check_vmlinux(options.vmlinux, device.arch)
        except InvalidArgument as exc:
            parser.error(str(exc))


def main() -> int:
    parser = setup_parser()
    argcomplete.autocomplete(parser)
    options = parser.parse_args()

    # Setup logging
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    LOG.addHandler(handler)
    LOG.setLevel(logging.DEBUG if options.debug else logging.INFO)

    if not options.device:
        if not (options.tuxmake or options.tuxbuild):
            parser.error("argument --device is required")

    if options.device and not options.device_dict:
        device_choices = [d.name for d in Device.list(virtual_device=True)]
        device_choices = sorted(set(device_choices))
        if options.device not in device_choices:
            parser.error(
                f"argument --device: invalid choice: '{options.device}' "
                f"(choose from {', '.join(device_choices)})"
            )

    if options.device_dict and not options.parameters.get("DISPATCHER_IP"):
        parser.error("argument missing --parameters DISPATCHER_IP='...'")

    if "hacking-session" in options.tests:
        options.enable_network = True
        if not options.parameters.get("PUB_KEY"):
            parser.error("argument missing --parameters PUB_KEY='...'")

    setup_gdb(parser, options)

    cache_dir = None
    if options.lava_definition or options.results_hooks or options.shared == []:
        options.save_outputs = True
    if options.save_outputs:
        if any(
            o is None
            for o in [
                options.log_file,
                options.log_file_html,
                options.log_file_text,
                options.log_file_yaml,
                options.results,
            ]
        ):
            cache_dir = get_new_output_dir(options.cache_dir)
            if options.log_file is None:
                options.log_file = cache_dir / "logs"
            if options.log_file_html is None:
                options.log_file_html = cache_dir / "logs.html"
            if options.log_file_text is None:
                options.log_file_text = cache_dir / "logs.txt"
            if options.log_file_yaml is None:
                options.log_file_yaml = cache_dir / "logs.yaml"
            if options.metadata is None:
                options.metadata = cache_dir / "metadata.json"
            if options.results is None:
                options.results = cache_dir / "results.json"
            try:
                save_reproducer(cache_dir, sys.argv)
            except OSError as exc:
                LOG.warning("Unable to save reproducer.sh: %s", exc)
    elif options.log_file is None:
        options.log_file = "-"

    artefacts = filter_artefacts(options)

    # Create the temp directory
    tmpdir = Path(tempfile.mkdtemp(prefix="tuxrun-"))
    LOG.debug(f"temporary directory: '{tmpdir}'")
    try:
        return run(options, tmpdir, cache_dir, artefacts)
    except (TuxLavaException, InvalidArgument) as exc:
        parser.error(str(exc))
    except FileNotFoundError as exc:
        err_msg = (
            f"Dependency not installed: {exc.filename}"
            if exc.filename in ["docker", "podman", "lava-run"]
            else str(exc)
        )
        parser.error(err_msg)
    except Exception as exc:
        LOG.error("Raised an exception %s", exc)
        raise
    finally:
        with contextlib.suppress(FileNotFoundError, PermissionError):
            shutil.rmtree(tmpdir)


def start():
    if __name__ == "__main__":
        sys.exit(main())


start()
