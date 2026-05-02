from flask import Flask, render_template, request, redirect, url_for, session, flash, send_file
import sqlite3
from werkzeug.security import generate_password_hash, check_password_hash
import os
from datetime import datetime
import difflib
from PyPDF2 import PdfReader
import requests
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from docx import Document  
from dotenv import load_dotenv
load_dotenv()

app = Flask(__name__)
app.secret_key = "secret123"

UPLOAD_FOLDER = 'uploads'
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER

DB = "users.db"

# ---------------- DATABASE ----------------
def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with get_db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            email TEXT UNIQUE,
            password TEXT
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS folders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            name TEXT,
            created_at TEXT
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            folder_id INTEGER,
            filename TEXT,
            uploaded_at TEXT
        )
        """)

        conn.commit()

# ---------------- FILE TEXT EXTRACTION ----------------
def extract_text(filepath):
    text = ""

    if filepath.endswith(".pdf"):
        reader = PdfReader(filepath)
        for page in reader.pages:
            text += page.extract_text() or ""

    elif filepath.endswith(".docx"):
        doc = Document(filepath)
        for para in doc.paragraphs:
            text += para.text + "\n"

    else:
        with open(filepath, 'r', encoding='utf-8') as f:
            text = f.read()

    return text.splitlines()

# ---------------- AI SUMMARY ----------------
def generate_summary(diff_text):
    url = "https://openrouter.ai/api/v1/chat/completions"

    headers = {
    "Authorization": f"Bearer {os.getenv('OPENROUTER_API_KEY')}",
    "Content-Type": "application/json",
    "HTTP-Referer": "http://localhost:5000",
    "X-Title": "DocAI Project"                 
}

    data = {
        "model": "openai/gpt-3.5-turbo",
        "messages": [
            {"role": "user", "content": f"""
Analyze the document changes and give:
1. Summary
2. Impact
3. Explanation

Diff:
{diff_text}
"""}
        ]
    }

    try:
        response = requests.post(url, headers=headers, json=data)
        result = response.json()

        print("API RESPONSE:", result)  # debug

        if "choices" in result:
            return result['choices'][0]['message']['content']
        else:
            return f"API Error: {result}"

    except Exception as e:
        return f"Error: {str(e)}"

# ---------------- ROUTES ----------------

@app.route('/')
def home():
    return render_template("home.html")

@app.route('/signup')
def signup_page():
    return render_template("signup.html")

@app.route('/signin')
def signin_page():
    return render_template("signin.html")

@app.route('/register', methods=['POST'])
def register():
    name = request.form.get("name")
    email = request.form.get("email")
    password = request.form.get("password")
    confirm = request.form.get("confirm")

    if password != confirm:
        flash("Passwords do not match")
        return redirect(url_for('signup_page'))

    hashed_password = generate_password_hash(password)

    try:
        with get_db() as conn:
            conn.execute(
                "INSERT INTO users (name, email, password) VALUES (?, ?, ?)",
                (name, email, hashed_password)
            )
            conn.commit()

        flash("Account created successfully")
        return redirect(url_for('signin_page'))

    except:
        flash("Email already exists")
        return redirect(url_for('signup_page'))

@app.route('/login', methods=['POST'])
def login():
    email = request.form.get("email")
    password = request.form.get("password")

    with get_db() as conn:
        user = conn.execute(
            "SELECT * FROM users WHERE email=?",
            (email,)
        ).fetchone()

    if user and check_password_hash(user['password'], password):
        session['user_id'] = user['id']
        session['name'] = user['name']
        return redirect(url_for('dashboard'))

    flash("Invalid email or password")
    return redirect(url_for('signin_page'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('signin_page'))

    with get_db() as conn:
        folders = conn.execute(
            "SELECT * FROM folders WHERE user_id=?",
            (session['user_id'],)
        ).fetchall()

    return render_template("dashboard.html", name=session['name'], folders=folders)

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('home'))

@app.route('/create-folder', methods=['POST'])
def create_folder():
    if 'user_id' not in session:
        return redirect(url_for('signin_page'))

    folder_name = request.form.get('folder_name')

    with get_db() as conn:
        cursor = conn.execute(
            "INSERT INTO folders (user_id, name, created_at) VALUES (?, ?, ?)",
            (session['user_id'], folder_name, datetime.now())
        )
        conn.commit()
        folder_id = cursor.lastrowid

    return redirect(url_for('folder_page', folder_id=folder_id))

@app.route('/folder/<int:folder_id>')
def folder_page(folder_id):
    if 'user_id' not in session:
        return redirect(url_for('signin_page'))

    with get_db() as conn:
        folder = conn.execute(
            "SELECT * FROM folders WHERE id=? AND user_id=?",
            (folder_id, session['user_id'])
        ).fetchone()

        files = conn.execute(
            "SELECT * FROM files WHERE folder_id=?",
            (folder_id,)
        ).fetchall()

        all_folders = conn.execute(
            "SELECT * FROM folders WHERE user_id=?",
            (session['user_id'],)
        ).fetchall()

    return render_template("folder.html", folder=folder, files=files, folders=all_folders)

@app.route('/upload-file/<int:folder_id>', methods=['POST'])
def upload_file(folder_id):
    file = request.files.get('file')

    filename = file.filename
    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    file.save(filepath)

    with get_db() as conn:
        conn.execute(
            "INSERT INTO files (folder_id, filename, uploaded_at) VALUES (?, ?, ?)",
            (folder_id, filename, datetime.now())
        )
        conn.commit()

    return redirect(url_for('folder_page', folder_id=folder_id))

@app.route('/compare/<int:folder_id>', methods=['POST'])
def compare_files(folder_id):
    file1 = request.form.get('file1')
    file2 = request.form.get('file2')

    path1 = os.path.join(app.config['UPLOAD_FOLDER'], file1)
    path2 = os.path.join(app.config['UPLOAD_FOLDER'], file2)

    try:
        text1 = extract_text(path1)
        text2 = extract_text(path2)

        diff = difflib.unified_diff(text1, text2, lineterm='')
        result = list(diff)

        matcher = difflib.SequenceMatcher(None, text1, text2)
        similarity = round(matcher.ratio() * 100, 2)

    except Exception as e:
        result = [f"Error: {str(e)}"]
        similarity = 0

    return render_template("compare.html",
        result=result,
        file1=file1,
        file2=file2,
        similarity=similarity,
        folder_id=folder_id
    )

@app.route('/summary/<int:folder_id>', methods=['POST'])
def get_summary(folder_id):
    file1 = request.form.get('file1')
    file2 = request.form.get('file2')

    path1 = os.path.join(app.config['UPLOAD_FOLDER'], file1)
    path2 = os.path.join(app.config['UPLOAD_FOLDER'], file2)

    text1 = extract_text(path1)
    text2 = extract_text(path2)

    diff = difflib.unified_diff(text1, text2, lineterm='')
    result = list(diff)

    diff_text = "\n".join(result)
    summary = generate_summary(diff_text)

    return render_template("summary.html", summary=summary)

# ---------------- VIEW FILE ----------------
@app.route('/view-file/<filename>')
def view_file(filename):

    filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
    content = ""

    try:
        # ✅ PDF
        if filename.endswith(".pdf"):
            reader = PdfReader(filepath)
            for page in reader.pages:
                text = page.extract_text()
                if text:
                    content += text + "\n"

        # ✅ DOCX
        elif filename.endswith(".docx"):
            doc = Document(filepath)
            for para in doc.paragraphs:
                content += para.text + "\n"

        # ✅ TXT
        else:
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read()

    except Exception as e:
        content = f"Error reading file: {str(e)}"

    return render_template("view_file.html", filename=filename, content=content)

# ---------------- DOWNLOAD SUMMARY ----------------
@app.route('/download-summary', methods=['POST'])
def download_summary():
    summary = request.form.get("summary")

    file_path = "summary.pdf"
    c = canvas.Canvas(file_path, pagesize=letter)

    y = 750
    for line in summary.split("\n"):
        c.drawString(40, y, line)
        y -= 15

    c.save()

    return send_file(file_path, as_attachment=True)

#===========delete the folder =============
@app.route('/delete-folder/<int:folder_id>', methods=['POST'])
def delete_folder(folder_id):

    if 'user_id' not in session:
        return redirect(url_for('signin_page'))

    with get_db() as conn:
        # delete files first
        conn.execute("DELETE FROM files WHERE folder_id=?", (folder_id,))

        # delete folder
        conn.execute("DELETE FROM folders WHERE id=? AND user_id=?", (folder_id, session['user_id']))

        conn.commit()

    return redirect(url_for('dashboard'))

#==================delete the version ====================
@app.route('/delete-file/<int:file_id>/<int:folder_id>', methods=['POST'])
def delete_file(file_id, folder_id):

    if 'user_id' not in session:
        return redirect(url_for('signin_page'))

    with get_db() as conn:
        conn.execute("DELETE FROM files WHERE id=?", (file_id,))
        conn.commit()

    return redirect(url_for('folder_page', folder_id=folder_id))

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if request.method == 'POST':
        email = request.form.get('email')
        new_password = request.form.get('new_password')

        hashed = generate_password_hash(new_password)

        with get_db() as conn:
            user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()

            if user:
                conn.execute("UPDATE users SET password=? WHERE email=?", (hashed, email))
                conn.commit()
                flash("Password updated successfully!")
                return redirect(url_for('signin_page'))
            else:
                flash("Email not found")

    return render_template("forgot_password.html")

# ---------------- RUN ----------------
if __name__ == "__main__":
    init_db()
    app.run(debug=True, host='0.0.0.0', port=5000)
