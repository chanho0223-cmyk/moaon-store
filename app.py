"""모아온 단골매장 실행 진입점.

개발: python app.py
운영: gunicorn -w 2 -b 0.0.0.0:8000 'app:app'
"""
import os

from moaon import create_app

app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=os.environ.get("MOAON_DEBUG", "0") == "1")
