"""Start the Chrome helper. The process name stays free of older bridge labels."""
from hailports.clip.local_bridge import serve

if __name__ == "__main__":
    serve()
