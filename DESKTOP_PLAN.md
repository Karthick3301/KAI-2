Goal: Add desktop control to KAI (the AI can open apps, websites, files on my Windows laptop).

Rules:
- Python only, tests with unittest
- Don't change existing KAI files (main.py, links.py, etc.) except in the final wiring stage
- Every tool is registered with a risk level: safe, confirm, or blocked
- Target OS is Windows
- Keep changes small, no new dependencies without asking

Stages:
Stage 1: tool registry + safety check + logger + open_url + open_app
Stage 2: file tools (create_file, list_folder, move_file)
Stage 3: system tools (screenshot, run_command)
Stage 4: connect the tools to KAI's AI