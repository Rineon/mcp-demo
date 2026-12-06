import asyncio
from copy import deepcopy
import json
import http.client
import os
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import demo_backend as backend
from build_fixtures import build
from local_server import call_tools, safe_child_env, validate_calls, CHILD_ENV_KEYS
import local_server


class HandlerTests(unittest.TestCase):
    def test_value_comparison_is_really_calculated(self):
        data = backend.plan_demo_upgrade("value", 190000)
        self.assertEqual(data["plan"]["plan"]["cash_cost_C"], 180000)
        self.assertEqual(data["plan"]["plan"]["steps"][0]["donor_id"], "demo-strong")
        self.assertEqual([r["plan"]["plan"]["cash_cost_C"] for r in data["comparison_routes"]], [180000,200000])
        self.assertEqual(data["plan"]["plan"]["final_stats"], {"a": 200, "b": 199})
        self.assertFalse(data["plan"]["search_truncated"])

    def test_owned_donor_changes_only_acquisition_cost(self):
        data = backend.plan_demo_upgrade("value", 150000, True)
        self.assertEqual(data["donors"][0]["price_basis"], "owned")
        self.assertEqual(data["plan"]["plan"]["donor_cost_C"], 0)
        self.assertEqual(data["plan"]["plan"]["cash_cost_C"], 80000)
        self.assertEqual(data["plan"]["plan"]["materials"]["cost_C"], 80000)

    def test_budget_failure_does_not_relax_the_user_budget(self):
        data = backend.plan_demo_upgrade("value", 150000)
        self.assertIsNone(data["plan"]["plan"])
        self.assertEqual(data["request"]["budget_C"], 150000)
        self.assertFalse(data["comparison_routes"][0]["budget_applied"])
        self.assertNotIn("budget_C", data["comparison_routes"][0]["request"])

    def test_overflow_actual_formula_and_rounds(self):
        data = backend.plan_demo_upgrade("overflow", 3100000)
        result = data["plan"]["plan"]
        self.assertEqual(set(result["final_stats"].values()), {200})
        self.assertEqual(result["fixed_fees_C"], 2985000)
        self.assertEqual(result["cash_cost_C"], 3085000)
        self.assertEqual(result["requirements"]["60422"], 20)
        self.assertEqual(result["steps"][0]["overflow"],
                         ["Strength","Magical Mitigation","Endurance","Strength","Strength"])
        self.assertEqual(backend.plan_demo_upgrade("overflow", 3100000, True)["plan"]["plan"]["cash_cost_C"], 2985000)

    def test_statistics_preserve_cycle_attempt_and_world_units(self):
        result = backend.get_collector_statistics("2026-10")
        attempts = result["totals"]["attempts"]
        self.assertEqual((attempts["known_cycles"], attempts["attempt_count"], attempts["recovered_after_retry"]), (12,13,1))
        self.assertEqual(result["totals"]["runs"]["live"]["total"], 24)
        self.assertEqual(sum(b["metrics"]["attempts"]["attempt_count"] for b in result["buckets"]), 13)
        self.assertEqual(result["coverage"]["source_completeness"], "not_proven")
        self.assertEqual(result["window_end"], "2026-11-01T00:00:00Z")

    def test_health_does_not_conflate_export_source_and_completion(self):
        result = backend.get_operations_health()
        self.assertEqual(result["services"][0]["states"][0]["interpretation"], "oneshot_idle_can_be_normal")
        cache = result["services"][1]["caches"][0]
        self.assertEqual((cache["freshness"], cache["scopes"][0]["source_freshness"]), ("fresh","stale"))
        self.assertEqual(result["services"][1]["business_completion"], "not_inferred_from_exit_status")

    def test_reject_invalid_inputs_and_unknown_tools(self):
        for arguments in (("value", True), ("value", -1), ("value", 10000001), ("other", 1), ("value", 1, "true")):
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                backend.plan_demo_upgrade(*arguments)
        for name, args in (("restart_service", {}), ("get_operations_health", {"service_ids": ["/etc/passwd"]}),
                           ("get_collector_statistics", {"period":"2026-10", "world":"isekai"})):
            with self.subTest(name=name), self.assertRaises(ValueError):
                backend.call_demo_tool(name,args)

    def test_no_shared_mutable_scenario(self):
        first = backend.plan_demo_upgrade("overflow", 3100000)
        before = deepcopy(first)
        first["request"]["inventory"]["60422"] = 0
        self.assertEqual(backend.plan_demo_upgrade("overflow", 3100000), before)

    def test_fifteen_stable_public_fixture_calls(self):
        fixture = build()
        self.assertEqual(len(fixture["calls"]), 15)
        self.assertEqual(fixture["version"], 1)
        self.assertEqual(len({json.dumps(c["arguments"], sort_keys=True) for c in fixture["calls"]}),15)
        self.assertTrue(all(c["data"]["data_source"] == "synthetic_demo" for c in fixture["calls"]))

    def test_bridge_allowlist_and_child_environment(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY":"must-not-propagate", "OPS_SSH_KEY_FILE":"must-not-propagate"}):
            env = safe_child_env()
        self.assertLessEqual(set(env),set(CHILD_ENV_KEYS))
        for payload in ({"calls": []}, {"calls": [{"name":"shell", "arguments":{}}]},
                        {"name":"get_operations_health", "arguments":{"path":"/etc/passwd"}}):
            with self.assertRaises(ValueError):
                validate_calls(payload)


class StdioSmokeTests(unittest.IsolatedAsyncioTestCase):
    async def test_three_real_mcp_tools_and_structure(self):
        from mcp import Client, StdioServerParameters
        server = StdioServerParameters(command=sys.executable, args=["-B",str(ROOT/"demo_mcp.py")],
                                       cwd=str(ROOT), env=safe_child_env())
        async with Client(server,read_timeout_seconds=15) as client:
            discovered = await client.list_tools()
            tools = getattr(discovered,"tools",discovered)
            self.assertEqual({t.name for t in tools},set(backend.TOOLS))
            self.assertTrue(all(t.annotations.read_only_hint and not t.annotations.open_world_hint for t in tools))
            invalid = await client.call_tool("plan_demo_upgrade", {"demo_case":"value","budget_C":True})
            self.assertTrue(invalid.is_error)
        calls = [{"name":"get_operations_health","arguments":{"service_ids":["collector","market-export"]}},
                 {"name":"get_collector_statistics","arguments":{"period":"2026-10"}},
                 {"name":"plan_demo_upgrade","arguments":{"demo_case":"overflow","budget_C":3100000,"owns_donor":False}}]
        results = await call_tools(calls)
        for call, result in zip(calls, results):
            self.assertEqual(result["data"],backend.call_demo_tool(call["name"],call["arguments"]))


class HTTPBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from http.server import ThreadingHTTPServer
        cls.server = ThreadingHTTPServer(("127.0.0.1",0),local_server.DemoHandler)
        cls.server.daemon_threads = True
        cls.thread = threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=3)

    def request(self,method,path,body=None,*,host="127.0.0.1:8846",origin="http://127.0.0.1:8846",content_type="application/json"):
        connection = http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=20)
        headers = {"Host":host,"Content-Type":content_type}
        if origin is not None:
            headers["Origin"] = origin
        connection.request(method,path,body=body,headers=headers)
        response = connection.getresponse()
        result = (response.status,response.read(),response.getheader("Content-Type"))
        connection.close()
        return result

    def test_http_host_origin_body_and_tool_boundaries(self):
        self.assertEqual(self.request("GET","/api/demo-info")[0],200)
        for host,origin in (("evil.example:8846","http://evil.example:8846"),
                            ("127.0.0.1:8846","https://evil.example")):
            self.assertEqual(self.request("GET","/api/demo-info",host=host,origin=origin)[0],403)
        self.assertEqual(self.request("POST","/api/tools/call","{}",origin=None)[0],403)
        self.assertEqual(self.request("POST","/api/tools/call","x"*65537)[0],413)
        self.assertEqual(self.request("POST","/api/tools/call","{}",content_type="text/plain")[0],415)
        self.assertEqual(self.request("POST","/api/tools/call",'{"name":"shell","arguments":{}}')[0],400)
        self.assertEqual(self.request("POST","/api/tools/call",'{"calls":[]}')[0],400)
        self.assertEqual(self.request("POST","/api/tools/call",'{"name":"get_operations_health","arguments":{"file":"x"}}')[0],400)
        self.assertEqual(self.request("GET","/../demo_backend.py")[0],404)
        self.assertEqual(self.request("GET","/%2e%2e/demo_backend.py")[0],404)
        self.assertEqual(self.request("GET","/.env")[0],404)

    def test_real_http_batch_uses_structured_mcp_results(self):
        calls = [{"name":"get_operations_health","arguments":{"service_ids":["collector","market-export"]}},
                 {"name":"get_collector_statistics","arguments":{"period":"2026-10","world":"all","sections":["runs","attempts"]}},
                 {"name":"plan_demo_upgrade","arguments":{"demo_case":"value","budget_C":190000,"owns_donor":False}}]
        status,body,_ = self.request("POST","/api/tools/call",json.dumps({"calls":calls}))
        self.assertEqual(status,200,body)
        result = json.loads(body)
        self.assertEqual(len(result["results"]),3)
        self.assertEqual(result["results"][2]["data"]["plan"]["plan"]["cash_cost_C"],180000)
        invalid = {"name":"plan_demo_upgrade","arguments":{"demo_case":"value","budget_C":True}}
        self.assertEqual(self.request("POST","/api/tools/call",json.dumps(invalid))[0],400)


if __name__ == "__main__":
    unittest.main()
