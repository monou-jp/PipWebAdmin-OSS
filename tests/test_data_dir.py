from pathlib import Path
import os

# Define the DATA_DIR constant directly, similar to index.py
DATA_DIR = Path(__file__).parent / "data"

print(f"Data directory path: {DATA_DIR}")

# Create the directory
DATA_DIR.mkdir(parents=True, exist_ok=True)

print(f"Directory created: {DATA_DIR.exists()}")

# Try to create a test file
test_file = DATA_DIR / "test.txt"
try:
    with open(test_file, 'w') as f:
        f.write("Test file for data directory")
    print(f"Test file created: {test_file}")
except Exception as e:
    print(f"Error creating test file: {e}")

# List the contents of the current directory to verify the data directory was created
print("\nContents of the current directory:")
for item in os.listdir(Path(__file__).parent):
    print(f"- {item}")