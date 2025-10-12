import pytest
import requests
import json
import time
import os
from pathlib import Path

# Configuration
BASE_URL = "http://localhost:8000"
WEBHOOK_ENDPOINT = f"{BASE_URL}/message"
WAIT_TIME = 10  # seconds between requests

# Path to test JSON files
TEST_DIR = Path(__file__).parent


@pytest.fixture(scope="session")
def check_server():
    """Check if the server is running before starting tests"""
    try:
        response = requests.get(f"{BASE_URL}/health", timeout=5)
        if response.status_code == 200:
            print(f"\n✅ Server is running at {BASE_URL}")
        else:
            pytest.fail(f"Server responded with status code {response.status_code}")
    except requests.exceptions.RequestException as e:
        pytest.fail(f"❌ Server is not running at {BASE_URL}. Error: {e}")


def load_test_json(filename):
    """Load a test JSON file"""
    file_path = TEST_DIR / filename
    try:
        with open(file_path, 'r') as f:
            return json.load(f)
    except FileNotFoundError:
        pytest.fail(f"Test file not found: {file_path}")
    except json.JSONDecodeError as e:
        pytest.fail(f"Invalid JSON in {filename}: {e}")


def send_update(update_data, description):
    """Send an update to the webhook and return the response"""
    print(f"\n📤 Sending: {description}")
    print(f"   Data: {json.dumps(update_data, indent=2)}")
    
    try:
        response = requests.post(
            WEBHOOK_ENDPOINT,
            json=update_data,
            timeout=30
        )
        
        print(f"   ✅ Status: {response.status_code}")
        print(f"   Response: {response.json()}")
        
        return response
    
    except requests.exceptions.RequestException as e:
        pytest.fail(f"Failed to send request: {e}")


class TestTelegramBot:
    """Test suite for Telegram bot webhook"""
    
    def test_01_hi_interaction(self, check_server):
        """Test hi.json - Initial user interaction"""
        update = load_test_json("hi.json")
        response = send_update(update, "Hi interaction (initial contact)")
        
        assert response.status_code == 200
        assert response.json().get("ok") is True
        
        time.sleep(WAIT_TIME)
    
    def test_02_lasagna_interaction(self, check_server):
        """Test lasagna.json - User requests lasagna recipe"""
        update = load_test_json("lasagna.json")
        response = send_update(update, "Lasagna recipe request")
        
        assert response.status_code == 200
        assert response.json().get("ok") is True
        
        time.sleep(WAIT_TIME)
    
    def test_03_select_interaction(self, check_server):
        """Test select.json - User selects an option"""
        update = load_test_json("select.json")
        response = send_update(update, "Option selection")
        
        assert response.status_code == 200
        assert response.json().get("ok") is True
        
        time.sleep(WAIT_TIME)
    
    def test_04_full_flow(self, check_server):
        """Test complete user flow: hi -> select -> lasagna"""
        print("\n" + "="*60)
        print("FULL FLOW TEST - Simulating complete user journey")
        print("="*60)
        
        # Step 1: Initial contact
        hi_update = load_test_json("hi.json")
        response1 = send_update(hi_update, "Step 1: Initial contact")
        assert response1.status_code == 200
        assert response1.json().get("ok") is True
        time.sleep(WAIT_TIME)
        
        # Step 2: Select option
        select_update = load_test_json("select.json")
        response2 = send_update(select_update, "Step 2: Select 'Create Meal'")
        assert response2.status_code == 200
        assert response2.json().get("ok") is True
        time.sleep(WAIT_TIME)
        
        # Step 3: Request recipe
        lasagna_update = load_test_json("lasagna.json")
        response3 = send_update(lasagna_update, "Step 3: Request lasagna recipe")
        assert response3.status_code == 200
        assert response3.json().get("ok") is True
        
        print("\n✅ Full flow completed successfully")


class TestErrorHandling:
    """Test error handling and edge cases"""
    
    def test_invalid_json(self, check_server):
        """Test sending invalid JSON"""
        print("\n🧪 Testing invalid JSON handling")
        
        try:
            response = requests.post(
                WEBHOOK_ENDPOINT,
                data="invalid json{{{",
                headers={"Content-Type": "application/json"},
                timeout=10
            )
            
            assert response.status_code == 200
            response_data = response.json()
            assert response_data.get("ok") is False
            print("   ✅ Invalid JSON handled correctly")
            
        except Exception as e:
            pytest.fail(f"Failed to handle invalid JSON: {e}")
    
    def test_empty_message(self, check_server):
        """Test sending empty message"""
        print("\n🧪 Testing empty message handling")
        
        empty_update = {
            "update_id": 999999,
            "message": {
                "message_id": 999,
                "from": {
                    "id": 8011429610,
                    "first_name": "Test",
                    "username": "testuser"
                },
                "chat": {
                    "id": 8011429610,
                    "first_name": "Test",
                    "username": "testuser",
                    "type": "private"
                },
                "date": 80114296100,
                "text": ""
            }
        }
        
        response = send_update(empty_update, "Empty text message")
        assert response.status_code == 200
        print("   ✅ Empty message handled correctly")
    
    def test_restart_command(self, check_server):
        """Test restart command"""
        print("\n🧪 Testing restart command")
        
        restart_update = {
            "update_id": 999998,
            "message": {
                "message_id": 998,
                "from": {
                    "id": 8011429610,
                    "first_name": "Test",
                    "username": "testuser"
                },
                "chat": {
                    "id": 8011429610,
                    "first_name": "Test",
                    "username": "testuser",
                    "type": "private"
                },
                "date": 80114296100,
                "text": "/restart"
            }
        }
        
        response = send_update(restart_update, "Restart command")
        assert response.status_code == 200
        assert response.json().get("ok") is True
        print("   ✅ Restart command handled correctly")


class TestHealthEndpoints:
    """Test health and status endpoints"""
    
    def test_health_endpoint(self, check_server):
        """Test /health endpoint"""
        print("\n🏥 Testing health endpoint")
        
        response = requests.get(f"{BASE_URL}/health", timeout=5)
        assert response.status_code == 200
        
        data = response.json()
        assert "status" in data
        assert "database" in data
        assert "timestamp" in data
        
        print(f"   Status: {data['status']}")
        print(f"   Database: {data['database']}")
        print("   ✅ Health check passed")
    
    def test_root_endpoint(self, check_server):
        """Test / endpoint"""
        print("\n🏠 Testing root endpoint")
        
        response = requests.get(f"{BASE_URL}/", timeout=5)
        assert response.status_code == 200
        
        data = response.json()
        assert "status" in data
        assert "timestamp" in data
        
        print(f"   Status: {data['status']}")
        print("   ✅ Root endpoint check passed")


# Custom pytest configuration
def pytest_configure(config):
    """Custom pytest configuration"""
    print("\n" + "="*60)
    print("🤖 TELEGRAM BOT TEST SUITE")
    print("="*60)
    print(f"Target: {BASE_URL}")
    print(f"Wait time between tests: {WAIT_TIME}s")
    print(f"Test directory: {TEST_DIR}")
    print("="*60)


def pytest_sessionfinish(session, exitstatus):
    """Custom session finish handler"""
    print("\n" + "="*60)
    if exitstatus == 0:
        print("✅ ALL TESTS PASSED")
    else:
        print("❌ SOME TESTS FAILED")
    print("="*60)


if __name__ == "__main__":
    # Run tests if executed directly
    pytest.main([__file__, "-v", "-s"])