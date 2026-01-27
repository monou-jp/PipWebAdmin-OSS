
import sys
import os
import re
from index import generate_password_hash, check_password_hash

def test_password_hashing():
    print("Testing password hashing...")
    password = "admin"
    hashed = generate_password_hash(password)
    print(f"Hashed: {hashed}")
    assert check_password_hash(hashed, password)
    assert not check_password_hash(hashed, "wrong_password")
    print("Password hashing test passed!")

def test_package_validation():
    print("Testing package name validation...")
    from index import validate_package_name
    
    valid_names = ["bottle", "jinja2", "Flask-Login", "peewee_orm", "numpy.core"]
    invalid_names = ["bottle; rm -rf /", "flask&ls", "peewee|cat /etc/passwd", "numpy`id`", "pkg'--version"]
    
    for name in valid_names:
        assert validate_package_name(name), f"Should be valid: {name}"
    
    for name in invalid_names:
        assert not validate_package_name(name), f"Should be invalid: {name}"
        
    print("Package name validation test passed!")

if __name__ == "__main__":
    sys.path.append(os.getcwd())
    try:
        test_password_hashing()
        test_package_validation()
        print("\nAll security tests passed!")
    except Exception:
        import traceback
        traceback.print_exc()
        sys.exit(1)
