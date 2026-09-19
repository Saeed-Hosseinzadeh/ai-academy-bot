import os

EXCLUDE = {'.git', '__pycache__', 'venv', '.venv', '.idea', '.vscode'}

for root, dirs, files in os.walk('.'):
    dirs[:] = [d for d in dirs if d not in EXCLUDE]
    level = root.replace('.', '').count(os.sep)
    indent = ' ' * 4 * level
    print(f"{indent}{os.path.basename(root)}/")
    subindent = ' ' * 4 * (level + 1)
    for f in files:
        if not f.endswith('.pyc'):
            print(f"{subindent}{f}")