"""TLS, routing, admission and capacity probes for the isolated local release."""

import concurrent.futures
import json
import ssl
import statistics
import time

import httpx
import rehearse_release as r


def main():
    context = ssl.create_default_context(cafile=str(r.WORK / "ca.crt"))
    report = {}
    with httpx.Client(
        base_url="https://localhost:18443",
        verify=context,
        timeout=120,
        trust_env=False,
        headers={"Origin": "https://localhost:18443"},
    ) as client:
        home = client.get("/")
        assert home.status_code == 200 and "<html" in home.text
        assert "script-src 'self'" in home.headers["content-security-policy"]
        assert home.headers["strict-transport-security"] == "max-age=86400"
        assert home.headers["x-content-type-options"] == "nosniff"
        for path in (
            "/.env",
            "/.git/config",
            "/docs",
            "/openapi.json",
            "/assets/absent.js",
        ):
            response = client.get(path)
            assert response.status_code == 404, (path, response.status_code)
        assert client.get("/api/v1/absent").status_code == 404
        assert client.get("/health/ready").status_code == 200
        assert client.get("/api/v1/capabilities").json()["live_ai"] is False
        assert (
            client.post(
                "/api/v1/sessions", headers={"Origin": "https://evil.example"}
            ).status_code
            == 403
        )
        issued = client.post(
            "/api/v1/sessions", headers={"Origin": "https://localhost:18443"}
        )
        assert issued.status_code == 201
        cookie = issued.headers["set-cookie"].lower()
        assert "secure" in cookie and "httponly" in cookie and "samesite=lax" in cookie
        client.headers["X-CSRF-Token"] = issued.json()["csrf_token"]
        conversation = client.post(
            "/api/v1/conversations", json={"title": "Synthetic release verification"}
        )
        assert conversation.status_code == 201
        turn = client.post(
            "/api/v1/conversations/" + conversation.json()["id"] + "/messages",
            json={
                "message": "museum history",
                "mode": "local",
                "task": "search_places",
                "arguments": {"query": "museum history"},
            },
            headers={"Idempotency-Key": "synthetic-release-sse-01"},
        )
        assert turn.status_code == 202
        events = client.get(turn.json()["events_url"])
        assert events.status_code == 200 and events.headers["content-type"].startswith(
            "text/event-stream"
        )
        assert "data:" in events.text
        outcome = client.get(turn.json()["status_url"])
        assert outcome.status_code == 200 and outcome.json()["status"] in {
            "succeeded",
            "completed",
        }, (outcome.json()["status"], outcome.json().get("result", {}).get("code"))
        report["local_agent_sse_completed"] = True
        report["tls_hostname_and_local_ca_verified"] = True
        report["headers_routes_csrf_secure_cookie"] = True
        query = {"query": "museum history", "limit": 10}
        warm = client.post("/api/v1/search/places", json=query)
        assert warm.status_code == 200 and warm.json()["results"]
        timings = []
        for _ in range(10):
            start = time.perf_counter()
            response = client.post("/api/v1/search/places", json=query)
            timings.append((time.perf_counter() - start) * 1000)
            assert response.status_code == 200
        report["warmed_sequential_search"] = {
            "requests": 10,
            "median_ms": round(statistics.median(timings), 2),
            "p95_ms": round(max(timings), 2),
        }

        def probe(i):
            start = time.perf_counter()
            response = client.post(
                "/api/v1/search/places",
                json=query,
                headers={"X-Forwarded-For": "198.51.100." + str(i + 1)},
            )
            return response.status_code, round((time.perf_counter() - start) * 1000, 2)

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(probe, range(35)))
        statuses = {
            str(code): sum(c == code for c, _ in results)
            for code in {c for c, _ in results}
        }
        assert set(statuses) <= {"200", "429"} and "429" in statuses
        report["spoofed_forwarded_ip_burst"] = {
            "requests": 35,
            "status_counts": statuses,
            "max_ms": max(ms for _, ms in results),
        }
    containers = {
        service: r.invoke(r.compose("ps", "-q", service)).strip()
        for service in ("api", "db", "caddy")
    }
    memory = {}
    for service, container in containers.items():
        info = json.loads(r.invoke(["docker", "inspect", container]))[0]
        assert not info["State"]["OOMKilled"]
        if service != "caddy":
            assert not any(info["NetworkSettings"]["Ports"].values()), (
                "Private service has published port"
            )
        if service != "db":
            assert (
                info["HostConfig"]["ReadonlyRootfs"]
                and info["Config"]["User"] == "10001:10001"
            )
            assert "ALL" in info["HostConfig"]["CapDrop"]
        current, peak = r.invoke(
            [
                "docker",
                "exec",
                container,
                "sh",
                "-c",
                "cat /sys/fs/cgroup/memory.current /sys/fs/cgroup/memory.peak",
            ]
        ).split()
        memory[service] = {
            "current_bytes": int(current),
            "peak_bytes": int(peak),
            "limit_bytes": info["HostConfig"]["Memory"],
            "oom_killed": False,
        }
    report["memory"] = memory
    report["allocated_headroom_on_2gib_bytes"] = 2 * 1024**3 - sum(
        item["limit_bytes"] for item in memory.values()
    )
    report["sampled_peak_sum_bytes"] = sum(
        item["peak_bytes"] for item in memory.values()
    )
    report["host_equivalence"] = (
        "Local Docker caps; not a measured cloud VM or OS capacity guarantee"
    )
    (r.WORK / "http-verification.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
