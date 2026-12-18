from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from urllib.error import URLError

from ride.mock_vllm import server as mock_server
from ride.registry import controller_adapter
from ride.sdk import PeerClient


def free_endpoint():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{listener.getsockname()[1]}"


@contextmanager
def temporary_model():
    with mock_server("127.0.0.1", 0) as model:
        worker = Thread(target=model.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{model.server_port}"
        finally:
            model.shutdown()
            worker.join()


@contextmanager
def child(arguments, log_path):
    with log_path.open("w+", encoding="utf-8") as log:
        process = subprocess.Popen(arguments, stdout=log, stderr=subprocess.STDOUT)
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


def wait_for(observe, condition, description, process=None):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            break
        try:
            value = observe()
        except URLError:
            time.sleep(0.05)
            continue
        if condition(value):
            return value
        time.sleep(0.05)
    raise AssertionError(f"Timed out waiting for {description}")


def specification(directory, backend):
    config = {
        "schema": "ride.controller/v1",
        "id": "template-smoke",
        "role": "course-starter",
        "endpoint": free_endpoint(),
        "backend": backend,
        "state_file": str(directory / "controller-state.json"),
    }
    if isinstance(backend, list):
        config["backends"] = config.pop("backend")
    path = directory / "controller.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return {
        "id": config["id"],
        "endpoint": config["endpoint"],
        "type": config["role"],
        "configuration": str(path),
        "configuration_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }


class ControllerSmokeTest(unittest.TestCase):
    def check_completion(self, client):
        response = client.post(
            "/v1/chat/completions",
            {"model": "mock-vllm", "messages": [{"role": "user", "content": "hello"}]},
        )
        self.assertEqual(response["choices"][0]["message"]["content"], "hello")
        self.assertEqual(response["ride_evidence_type"], "mock")
        return response

    def check_request(self, endpoint):
        client = PeerClient(endpoint, timeout=4)
        response = self.check_completion(client)
        self.assertEqual(client.get("/status")["completed"], 1)
        return response

    def test_installed_adapter_and_real_cpu_request(self):
        with TemporaryDirectory() as work, temporary_model() as backend:
            directory = Path(work).resolve()
            spec = specification(directory, backend)
            adapter = controller_adapter(spec["type"])
            self.assertIsNotNone(adapter)
            with self.assertRaisesRegex(ValueError, "SHA256"):
                adapter.command({**spec, "configuration_sha256": "0" * 64})
            args = shlex.split(adapter.command(spec))
            self.assertEqual(args[0], "python")
            log = directory / "controller.log"
            with child([sys.executable, *args[1:]], log) as process:
                try:
                    result = wait_for(
                        lambda: adapter.probe(spec),
                        lambda value: value["controller_ready"],
                        "SDK probe",
                        process,
                    )
                    self.assertEqual(result["identity"]["backend"], backend)
                    self.check_request(spec["endpoint"])
                except (AssertionError, OSError):
                    print(log.read_text(encoding="utf-8", errors="replace"))
                    raise

    @unittest.skipUnless(
        os.name == "posix" and os.environ.get("RIDE_MANAGED_SMOKE") == "1",
        "Set RIDE_MANAGED_SMOKE=1 on Linux or WSL to run the managed lifecycle",
    )
    def test_local_ride_starts_stops_and_restarts_controller(self):
        with TemporaryDirectory() as work, temporary_model() as backend:
            directory = Path(work).resolve()
            spec = specification(directory, backend)
            name = spec["id"]
            management = free_endpoint()
            management_log = directory / "ride.log"
            manager = [
                sys.executable,
                "-m",
                "ride",
                "start",
                "--executor",
                "local",
                "--listen",
                management.removeprefix("http://"),
                "--workspace",
                "course-smoke",
                "--state-file",
                str(directory / "ride-state.json"),
            ]

            def ride(*args):
                result = subprocess.run(
                    [sys.executable, "-m", "ride", *args, "--address", management],
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if result.returncode:
                    raise AssertionError(f"RIDE {' '.join(args)}: {result.stderr}")
                return json.loads(result.stdout)

            def describe():
                return ride("describe", "controller", name)

            cli_spec = directory / "instance.json"
            cli_spec.write_text(
                json.dumps({key: value for key, value in spec.items() if key != "id"}),
                encoding="utf-8",
            )
            with child(manager, management_log) as process:
                running = False
                try:
                    wait_for(
                        lambda: PeerClient(management, timeout=2).get("/healthz"),
                        lambda value: True,
                        "RIDE management",
                        process,
                    )
                    original = ride(
                        "start",
                        "controller",
                        spec["type"],
                        "--name",
                        name,
                        "--config",
                        str(cli_spec),
                    )
                    running = True
                    first = wait_for(
                        describe, lambda info: info["ready"], "first Controller"
                    )
                    self.assertEqual(first["job_id"], original["job_id"])
                    first_response = self.check_request(spec["endpoint"])
                    ride("stop", "controller", name)
                    running = False
                    stopped = describe()
                    self.assertEqual(stopped["job_status"], "STOPPED")
                    model = PeerClient(backend, timeout=2)
                    self.assertEqual(model.get("/health")["status"], "ok")
                    direct_response = self.check_completion(model)
                    restarted = ride("start", "controller", name)
                    running = True
                    ready = wait_for(
                        describe, lambda info: info["ready"], "restarted Controller"
                    )
                    self.assertEqual(restarted["job_id"], ready["job_id"])
                    self.assertNotEqual(ready["job_id"], first["job_id"])
                    restarted_response = self.check_request(spec["endpoint"])
                    evidence = {
                        "configuration": json.loads(
                            Path(spec["configuration"]).read_text()
                        ),
                        "registration": spec,
                        "started": first,
                        "response_via_controller": first_response,
                        "stopped": stopped,
                        "response_direct_to_model": direct_response,
                        "restarted": ready,
                        "response_via_restarted_controller": restarted_response,
                    }
                    print(
                        json.dumps(evidence, indent=2, ensure_ascii=False), flush=True
                    )
                except (AssertionError, OSError):
                    print(management_log.read_text(encoding="utf-8", errors="replace"))
                    raise
                finally:
                    if running:
                        ride("stop", "controller", name)

    def test_round_robin_two_backends(self):
        with (
            TemporaryDirectory() as work,
            temporary_model() as a,
            temporary_model() as b,
        ):
            directory = Path(work).resolve()
            spec = specification(directory, [a, b])
            adapter = controller_adapter(spec["type"])
            with child(
                shlex.split(adapter.command(spec)), directory / "route.log"
            ) as process:
                wait_for(
                    lambda: adapter.probe(spec),
                    lambda v: v["controller_ready"],
                    "router ready",
                    process,
                )
                client = PeerClient(spec["endpoint"], timeout=4)
                for target, expected in [(a, 1), (b, 1), (a, 2), (b, 2)]:
                    response = self.check_completion(client)
                    self.assertEqual(response["id"], f"mock-{expected}")
                    self.assertEqual(client.get("/status")["last_backend"], target)
                    print(f"target={target} receipt={response['id']}")
                self.assertEqual(client.get("/status")["per_backend"], {a: 2, b: 2})

    def test_failed_route_is_not_retried(self):
        from ride.sdk import ApiError

        with TemporaryDirectory() as work, temporary_model() as healthy:
            directory = Path(work).resolve()
            with socket.socket() as closed:
                closed.bind(("127.0.0.1", 0))
                offline = f"http://127.0.0.1:{closed.getsockname()[1]}"
                spec = specification(directory, [offline, healthy])
                adapter = controller_adapter(spec["type"])
                with child(
                    shlex.split(adapter.command(spec)), directory / "route.log"
                ) as process:
                    wait_for(
                        lambda: adapter.probe(spec),
                        lambda v: v["controller_ready"],
                        "router ready",
                        process,
                    )
                    client = PeerClient(spec["endpoint"], timeout=4)
                    with self.assertRaises(ApiError) as error:
                        self.check_completion(client)
                    self.assertEqual(error.exception.status, 502)
                    self.assertEqual(client.get("/status")["per_backend"][healthy], 0)
                    self.assertEqual(self.check_completion(client)["id"], "mock-1")
                    self.assertEqual(client.get("/status")["failed"], 1)
