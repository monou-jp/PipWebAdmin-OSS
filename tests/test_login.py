"""
Test script to verify the login functionality after the fix.
This script simulates a login request and checks if the session is set correctly.
"""

import sys
import os
import json
from bottle import Bottle, request, response
from itsdangerous import TimestampSigner

# Add the current directory to the path so we can import from index.py
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

# Import the SessionManager class from index.py
from index import SessionManager

def test_session_manager():
    """Test the SessionManager class to verify the fix."""
    print("Testing SessionManager...")
    
    # Create a session manager with a test secret key
    session_manager = SessionManager(secret_key="test_secret_key")
    
    # Create a test session
    test_session = {
        'logged_in': True,
        'username': 'test_user',
        'is_admin': False
    }
    
    # Set the session
    try:
        session_manager.set_session(test_session)
        print("Session set successfully!")
        
        # Get the cookie that was set
        cookie_value = response.headerlist[-1][1].split('=')[1].split(';')[0]
        print(f"Cookie value: {cookie_value}")
        
        # Verify the cookie is a string
        print(f"Cookie type: {type(cookie_value)}")
        
        # Try to decode and verify the session data
        signer = TimestampSigner("test_secret_key")
        decoded_data = signer.unsign(cookie_value.encode('utf-8')).decode('utf-8')
        session_data = json.loads(decoded_data)
        
        print(f"Decoded session data: {session_data}")
        assert session_data == test_session, "Session data doesn't match!"
        
        print("Test passed! The session was set and retrieved correctly.")
        return True
    except Exception as e:
        print(f"Error: {e}")
        return False

if __name__ == "__main__":
    # Initialize bottle app and request/response objects
    app = Bottle()
    
    # Run the test
    success = test_session_manager()
    
    if success:
        print("\nThe fix was successful! The login functionality should now work correctly.")
    else:
        print("\nThe test failed. The fix may not have resolved the issue.")