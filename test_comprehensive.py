#!/usr/bin/env python3
"""
Comprehensive Test Suite for OSM Edit MCP Server
Runs a selection of live checks against the development API
Handles authentication status and known API limitations gracefully

This suite performs REAL WRITES. It opens a changeset and creates nodes. It is
therefore pinned to the OSM development API and will refuse to run against
production, independently of what .env says. The server itself is normally
configured for production; that setting must never leak into this file, or a
verification run would publish test data to the live map.
"""

import argparse
import asyncio
import json
import logging
import os
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime

__test__ = False

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Run integration tests that write real test nodes to OSM development.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--allow-dev-writes",
        action="store_true",
        required=True,
        help="Allow a real changeset and test nodes on the official development API",
    )
    args = parser.parse_args()
    # Select development before importing the server configuration singleton.
    os.environ["OSM_USE_DEV_API"] = "true"
    sys.path.insert(0, str(Path(__file__).parent / "src"))

from osm_edit_mcp.server import (
    bulk_create_places,
    check_authentication,
    close_changeset,
    config,
    create_changeset,
    create_osm_node,
    create_place_from_description,
    export_osm_data,
    find_nearby_amenities,
    get_changeset,
    get_changeset_history,
    get_osm_elements_in_area,
    get_osm_node,
    get_osm_statistics,
    get_place_info,
    get_server_info,
    parse_natural_language_osm_request,
    smart_geocode,
    validate_coordinates,
    validate_osm_data,
)


class TestResult:
    """Represents the result of a single test"""
    def __init__(self, tool_name: str, success: bool, message: str,
                 duration: float = 0.0, error: Optional[str] = None):
        self.tool_name = tool_name
        self.success = success
        self.message = message
        self.duration = duration
        self.error = error
        self.timestamp = datetime.now().isoformat()

class OSMTestSuite:
    """Fixed test suite for OSM Edit MCP tools"""

    def __init__(self, *, allow_dev_writes: bool = False):
        self.allow_dev_writes = allow_dev_writes
        self.results: List[TestResult] = []
        self.setup_logging()
        self.is_authenticated = False

    def setup_logging(self):
        """Setup logging for the test suite"""
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
            handlers=[
                logging.StreamHandler(),
                logging.FileHandler('test_results.log')
            ]
        )
        self.logger = logging.getLogger(__name__)

    async def run_test(self, test_name: str, test_func, *args, **kwargs) -> TestResult:
        """Run a single test and return result"""
        start_time = asyncio.get_event_loop().time()

        try:
            self.logger.info(f"Testing {test_name}...")
            result = await test_func(*args, **kwargs)

            duration = asyncio.get_event_loop().time() - start_time

            if isinstance(result, dict) and result.get('success'):
                data = result.get("data")
                if test_name == "create_place_from_description":
                    if not (data or {}).get("node_creation", {}).get("success"):
                        raise ValueError("The described node was not created")
                if test_name == "bulk_create_places":
                    if (data or {}).get("successful_creates") != len(args[0]):
                        raise ValueError("The bulk operation did not create every node")
                return TestResult(test_name, True, "Test passed", duration)
            elif isinstance(result, dict) and not result.get('success'):
                error_msg = result.get('error', 'Unknown error')
                return TestResult(test_name, False, f"Test failed: {error_msg}", duration, error_msg)
            else:
                return TestResult(test_name, True, "Test completed", duration)

        except Exception as e:
            duration = asyncio.get_event_loop().time() - start_time
            error_msg = f"{type(e).__name__}: {str(e)}"
            self.logger.error(f"Test {test_name} failed: {error_msg}")
            return TestResult(test_name, False, f"Test failed with exception", duration, error_msg)

    async def test_authentication(self):
        """Check authentication status"""
        self.logger.info("=== Checking Authentication ===")

        auth_result = await self.run_test("check_authentication", check_authentication)
        self.results.append(auth_result)
        self.is_authenticated = auth_result.success

        if self.is_authenticated:
            self.logger.info("✅ Authentication successful")
        else:
            self.logger.warning("⚠️ No authentication available - write tests will be skipped")

        return self.is_authenticated

    async def test_read_operations(self):
        """Test all read-only operations"""
        self.logger.info("=== Testing Read Operations ===")

        # Test 1: Get server info
        result = await self.run_test("get_server_info", get_server_info)
        self.results.append(result)

        # Test 2: Validate coordinates
        result = await self.run_test("validate_coordinates", validate_coordinates, 51.5074, -0.1278)
        self.results.append(result)

        # Test 3: Get OSM node (using known existing node)
        result = await self.run_test("get_osm_node", get_osm_node, 150537)
        self.results.append(result)

        # Test 4: Get elements in area (small area in London with correct bbox format)
        # bbox format: minlon,minlat,maxlon,maxlat
        result = await self.run_test("get_osm_elements_in_area", get_osm_elements_in_area,
                                   "-0.1280,51.5070,-0.1270,51.5080")
        self.results.append(result)

        # Test 5: Find nearby amenities
        result = await self.run_test("find_nearby_amenities", find_nearby_amenities,
                                   51.5074, -0.1278, 500, "restaurant")
        self.results.append(result)

        # Test 6: Get place info
        result = await self.run_test("get_place_info", get_place_info, "London")
        self.results.append(result)

        # Test 8: Smart geocode
        result = await self.run_test("smart_geocode", smart_geocode,
                                   "10 Downing Street, London")
        self.results.append(result)

        # Test 9: Parse natural language request
        result = await self.run_test("parse_natural_language_osm_request",
                                   parse_natural_language_osm_request,
                                   "Find Italian restaurants near the London Eye")
        self.results.append(result)

        # Test 10: Export OSM data (small area with correct bbox)
        result = await self.run_test("export_osm_data", export_osm_data,
                                   "-0.1280,51.5070,-0.1270,51.5080", "json")
        self.results.append(result)

        # Test 11: Get OSM statistics (small area with correct bbox)
        result = await self.run_test("get_osm_statistics", get_osm_statistics,
                                   "-0.1280,51.5070,-0.1270,51.5080")
        self.results.append(result)

        # Test 12: Get changeset history
        result = await self.run_test("get_changeset_history", get_changeset_history,
                                   None, 5)
        self.results.append(result)

        # Test 13: Validate OSM data
        test_data = {
            "type": "node",
            "lat": 51.5074,
            "lon": -0.1278,
            "tags": {"name": "Test Location", "amenity": "restaurant"},
        }
        result = await self.run_test("validate_osm_data", validate_osm_data, test_data)
        self.results.append(result)

    async def test_write_operations(self):
        """Use a single explicitly authorized development changeset for all writes."""
        if not self.allow_dev_writes or not self.is_authenticated:
            self.logger.warning(
                "Skipping real edits without consent and authentication"
            )
            return
        assert_not_production()
        changeset_id = None

        async def open_once():
            nonlocal changeset_id
            result = await create_changeset("Test changeset for OSM Edit MCP")
            if result.get("success"):
                ref = result.get("data", {}).get("changeset_id")
                if type(ref) is not int or ref <= 0:
                    raise ValueError(
                        "Missing changeset ID. Inspect the account before retrying."
                    )
                changeset_id = ref
            return result

        self.results.append(await self.run_test("create_changeset", open_once))
        if changeset_id is None:
            return
        try:
            self.results.append(
                await self.run_test("get_changeset", get_changeset, changeset_id)
            )
            number = random.randint(1000, 9999)
            self.results.append(
                await self.run_test(
                    "create_osm_node",
                    create_osm_node,
                    44.80366,
                    20.48639,
                    {"name": f"Test Node {number}", "amenity": "restaurant"},
                    changeset_id=changeset_id,
                )
            )
            self.results.append(
                await self.run_test(
                    "create_place_from_description",
                    create_place_from_description,
                    f"Add a coffee shop called 'Test Cafe {number}' at 44.80366, 20.48639",
                    changeset_id=changeset_id,
                )
            )
            self.results.append(
                await self.run_test(
                    "bulk_create_places",
                    bulk_create_places,
                    [
                        {
                            "name": f"Test Restaurant {number}",
                            "lat": 44.80366,
                            "lon": 20.48639,
                            "type": "restaurant",
                        }
                    ],
                    changeset_id=changeset_id,
                )
            )
        finally:
            self.results.append(
                await self.run_test("close_changeset", close_changeset, changeset_id)
            )

    async def run_all_tests(self):
        """Run all test suites"""
        self.logger.info("Starting OSM Edit MCP integration tests...")
        self.logger.info(
            f"API Mode: {'Development' if config.is_development_api else 'Production'}"
        )
        self.logger.info(f"API Base URL: {config.current_api_base_url}")

        start_time = asyncio.get_event_loop().time()

        # Check authentication first
        await self.test_authentication()

        # Run test suites
        await self.test_read_operations()
        await self.test_write_operations()

        total_duration = asyncio.get_event_loop().time() - start_time

        # Generate report
        self.generate_report(total_duration)

    def generate_report(self, total_duration: float):
        """Generate test report"""
        total_tests = len(self.results)
        passed_tests = sum(1 for r in self.results if r.success)
        failed_tests = total_tests - passed_tests

        print("\n" + "="*80)
        print("OSM EDIT MCP SERVER - COMPREHENSIVE TEST REPORT")
        print("="*80)
        print(f"Test Suite Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        print(f"Configuration: {'Development' if config.is_development_api else 'Production'}")
        print(f"API Base URL: {config.current_api_base_url}")
        print(f"Authenticated: {'Yes' if self.is_authenticated else 'No'}")
        print(f"Total Duration: {total_duration:.2f} seconds")
        print(f"Total Tests: {total_tests}")
        print(f"Passed: {passed_tests}")
        print(f"Failed: {failed_tests}")
        print(f"Success Rate: {(passed_tests/total_tests)*100:.1f}%")

        # Show results
        print("\n" + "="*80)
        print("TEST RESULTS")
        print("="*80)

        for i, result in enumerate(self.results, 1):
            status = "✅ PASS" if result.success else "❌ FAIL"
            print(f"{i:2d}. {status} {result.tool_name:<35} ({result.duration:.2f}s)")
            if not result.success and result.error:
                print(f"    Error: {result.error}")

        # Save report
        report_data = {
            "timestamp": datetime.now().isoformat(),
            "configuration": {
                "is_development": config.is_development_api,
                "api_base_url": config.current_api_base_url,
                "authenticated": self.is_authenticated
            },
            "summary": {
                "total_tests": total_tests,
                "passed": passed_tests,
                "failed": failed_tests,
                "success_rate": (passed_tests/total_tests)*100 if total_tests > 0 else 0
            },
            "results": [
                {
                    "tool_name": r.tool_name,
                    "success": r.success,
                    "message": r.message,
                    "duration": r.duration,
                    "error": r.error,
                    "timestamp": r.timestamp
                }
                for r in self.results
            ]
        }

        with open("test_report.json", "w") as f:
            json.dump(report_data, f, indent=2)

        print(f"\nDetailed report saved to: test_report.json")
        print(f"Logs saved to: test_results.log")

def assert_not_production():
    """Abort unless the suite is pointed at the OSM development API.

    This is a hard stop, not a warning: the write tests below create real
    changesets and nodes, and on production those become permanent edits to a
    public database that other people have to clean up.
    """
    if not config.is_development_api:
        print("=" * 60)
        print("ABORTED: test suite is not pointed at the development API.")
        print(f"  Resolved API base URL: {config.current_api_base_url}")
        print("  Expected a URL on api06.dev.openstreetmap.org.")
        print()
        print("  This suite creates real changesets and nodes. Running it")
        print("  against production would publish test data to the live map.")
        print("=" * 60)
        sys.exit(1)


async def main(*, allow_dev_writes: bool) -> int:
    """Run the explicit live integration suite and report any failures."""
    assert_not_production()
    print(f"Writing test nodes to the development API at {config.current_api_base_url}")
    test_suite = OSMTestSuite(allow_dev_writes=allow_dev_writes)
    await test_suite.run_all_tests()
    return int(any(not result.success for result in test_suite.results))


if __name__ == "__main__":
    sys.exit(asyncio.run(main(allow_dev_writes=args.allow_dev_writes)))
