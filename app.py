from flask import Flask, render_template, request, redirect, url_for, session, flash, g
import sqlite3
from pathlib import Path
from werkzeug.security import generate_password_hash, check_password_hash
import json
import csv
from datetime import datetime, timezone, timedelta
import random
import smtplib
from email.message import EmailMessage
import os

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / 'recipes.db'
SEED_CSV = BASE_DIR / 'data' / 'recipes.csv'

app = Flask(__name__, template_folder='app/templates', static_folder='app/static')
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-only-secret-change-me')

# Email config: replace these with your real sender details.
# For Gmail, use a Google App Password, not your regular password.
app.config['MAIL_SERVER'] = 'smtp.gmail.com'
app.config['MAIL_PORT'] = 465
app.config['MAIL_USE_SSL'] = True
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_FROM'] = os.environ.get('MAIL_FROM', '')
app.config['VERIFICATION_CODE_MINUTES'] = 10


def utc_now():
    return datetime.now(timezone.utc)


def utc_now_iso():
    return utc_now().isoformat()


def parse_iso_datetime(value: str):
    return datetime.fromisoformat(value)


def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop('db', None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute(
        '''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        '''
    )
    db.execute(
        '''
        CREATE TABLE IF NOT EXISTS pending_users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            verification_code TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        '''
    )
    db.execute(
        '''
        CREATE TABLE IF NOT EXISTS recipes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            ingredients_json TEXT NOT NULL,
            steps_json TEXT NOT NULL,
            owner_id INTEGER,
            source_seed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (owner_id) REFERENCES users(id)
        )
        '''
    )
    db.commit()

    seed_count = db.execute('SELECT COUNT(*) AS count FROM recipes WHERE source_seed = 1').fetchone()['count']
    if seed_count == 0 and SEED_CSV.exists():
        with open(SEED_CSV, newline='', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                ingredients = [
                    {'name': part.split(':', 1)[0].strip(), 'amount': part.split(':', 1)[1].strip() if ':' in part else ''}
                    for part in row['ingredients'].split('|') if part.strip()
                ]
                steps = [step.strip() for step in row['steps'].split('|') if step.strip()]
                now = utc_now_iso()
                db.execute(
                    '''
                    INSERT INTO recipes (title, description, ingredients_json, steps_json, owner_id, source_seed, created_at, updated_at)
                    VALUES (?, ?, ?, ?, NULL, 1, ?, ?)
                    ''',
                    (row['title'].strip(), row.get('description', '').strip(), json.dumps(ingredients), json.dumps(steps), now, now)
                )
        db.commit()

    db.execute('DELETE FROM pending_users WHERE expires_at < ?', (utc_now_iso(),))
    db.commit()
    db.close()

with app.app_context():
    init_db()

@app.before_request
def load_logged_in_user():
    user_id = session.get('user_id')
    if user_id is None:
        g.user = None
    else:
        g.user = get_db().execute('SELECT * FROM users WHERE id = ?', (user_id,)).fetchone()


def login_required(view):
    from functools import wraps

    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if g.user is None:
            flash('Please log in first.')
            return redirect(url_for('login'))
        return view(*args, **kwargs)

    return wrapped_view


def parse_recipe_form(form):
    title = form.get('title', '').strip()
    description = form.get('description', '').strip()
    ingredient_names = form.getlist('ingredient_name')
    ingredient_amounts = form.getlist('ingredient_amount')
    step_texts = form.getlist('step_text')

    ingredients = []
    for name, amount in zip(ingredient_names, ingredient_amounts):
        name = name.strip()
        amount = amount.strip()
        if name:
            ingredients.append({'name': name, 'amount': amount})

    steps = [s.strip() for s in step_texts if s.strip()]
    return title, description, ingredients, steps


def generate_verification_code():
    return f"{random.randint(0, 999999):06d}"


def send_verification_email(to_email: str, username: str, code: str):
    mail_user = app.config.get('MAIL_USERNAME', '').strip()
    mail_password = app.config.get('MAIL_PASSWORD', '').strip()
    if not mail_user or not mail_password or 'your_' in mail_user or 'your_' in mail_password:
        raise RuntimeError('Email sender is not configured yet.')

    msg = EmailMessage()
    msg['Subject'] = 'Your Recipe Vault verification code'
    msg['From'] = app.config['MAIL_FROM']
    msg['To'] = to_email
    msg.set_content(
        f"""Hi {username},

Your Recipe Vault verification code is: {code}

It expires in {app.config['VERIFICATION_CODE_MINUTES']} minutes.

If you did not request this, you can ignore this email.
"""
    )

    if app.config.get('MAIL_USE_SSL', True):
        with smtplib.SMTP_SSL(app.config['MAIL_SERVER'], app.config['MAIL_PORT']) as smtp:
            smtp.login(mail_user, mail_password)
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(app.config['MAIL_SERVER'], app.config['MAIL_PORT']) as smtp:
            smtp.starttls()
            smtp.login(mail_user, mail_password)
            smtp.send_message(msg)


def create_or_update_pending_user(username: str, email: str, password: str):
    db = get_db()
    code = generate_verification_code()
    now = utc_now()
    expires_at = now + timedelta(minutes=app.config['VERIFICATION_CODE_MINUTES'])
    password_hash = generate_password_hash(password)

    existing = db.execute('SELECT id FROM pending_users WHERE email = ?', (email,)).fetchone()
    if existing:
        db.execute(
            '''
            UPDATE pending_users
            SET username = ?, password_hash = ?, verification_code = ?, expires_at = ?, updated_at = ?
            WHERE email = ?
            ''',
            (username, password_hash, code, expires_at.isoformat(), now.isoformat(), email)
        )
    else:
        db.execute(
            '''
            INSERT INTO pending_users (username, email, password_hash, verification_code, expires_at, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ''',
            (username, email, password_hash, code, expires_at.isoformat(), now.isoformat(), now.isoformat())
        )
    db.commit()
    return code


def create_user_from_pending(pending_user):
    db = get_db()
    now = utc_now_iso()
    cursor = db.execute(
        'INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)',
        (pending_user['username'], pending_user['email'], pending_user['password_hash'], now)
    )
    db.execute('DELETE FROM pending_users WHERE id = ?', (pending_user['id'],))
    db.commit()
    return cursor.lastrowid


@app.route('/')
@login_required
def index():
    db = get_db()
    search = request.args.get('q', '').strip()
    if search:
        recipes = db.execute(
            '''
            SELECT recipes.*, users.username AS owner_username
            FROM recipes
            LEFT JOIN users ON recipes.owner_id = users.id
            WHERE recipes.title LIKE ? OR recipes.description LIKE ?
            ORDER BY recipes.updated_at DESC
            ''',
            (f'%{search}%', f'%{search}%')
        ).fetchall()
    else:
        recipes = db.execute(
            '''
            SELECT recipes.*, users.username AS owner_username
            FROM recipes
            LEFT JOIN users ON recipes.owner_id = users.id
            ORDER BY recipes.updated_at DESC
            '''
        ).fetchall()
    return render_template('index.html', recipes=recipes, search=search)


@app.route('/dashboard')
@login_required
def dashboard():
    my_recipes = get_db().execute(
        'SELECT * FROM recipes WHERE owner_id = ? ORDER BY updated_at DESC',
        (g.user['id'],)
    ).fetchall()
    return render_template('dashboard.html', my_recipes=my_recipes)


@app.route('/recipe/<int:recipe_id>')
@login_required
def recipe_detail(recipe_id):
    recipe = get_db().execute(
        '''
        SELECT recipes.*, users.username AS owner_username
        FROM recipes
        LEFT JOIN users ON recipes.owner_id = users.id
        WHERE recipes.id = ?
        ''',
        (recipe_id,)
    ).fetchone()
    if recipe is None:
        flash('Recipe not found.')
        return redirect(url_for('index'))

    ingredients = json.loads(recipe['ingredients_json'])
    steps = json.loads(recipe['steps_json'])
    can_edit = g.user and recipe['owner_id'] == g.user['id']
    return render_template('recipe_detail.html', recipe=recipe, ingredients=ingredients, steps=steps, can_edit=can_edit)


@app.route('/add', methods=['GET', 'POST'])
@login_required
def add_recipe():
    if request.method == 'POST':
        title, description, ingredients, steps = parse_recipe_form(request.form)
        if not title:
            flash('Title is required.')
        elif not ingredients:
            flash('Add at least one ingredient.')
        elif not steps:
            flash('Add at least one step.')
        else:
            now = utc_now_iso()
            get_db().execute(
                '''
                INSERT INTO recipes (title, description, ingredients_json, steps_json, owner_id, source_seed, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                ''',
                (title, description, json.dumps(ingredients), json.dumps(steps), g.user['id'], now, now)
            )
            get_db().commit()
            flash('Recipe added. Everyone on the platform can now view it, but only you can edit it.')
            return redirect(url_for('dashboard'))
    return render_template('recipe_form.html', recipe=None, ingredients=[], steps=[])


@app.route('/edit/<int:recipe_id>', methods=['GET', 'POST'])
@login_required
def edit_recipe(recipe_id):
    db = get_db()
    recipe = db.execute('SELECT * FROM recipes WHERE id = ?', (recipe_id,)).fetchone()
    if recipe is None:
        flash('Recipe not found.')
        return redirect(url_for('index'))
    if recipe['owner_id'] != g.user['id']:
        flash('You can only edit recipes you created.')
        return redirect(url_for('recipe_detail', recipe_id=recipe_id))

    if request.method == 'POST':
        title, description, ingredients, steps = parse_recipe_form(request.form)
        if not title:
            flash('Title is required.')
        elif not ingredients:
            flash('Add at least one ingredient.')
        elif not steps:
            flash('Add at least one step.')
        else:
            now = utc_now_iso()
            db.execute(
                '''
                UPDATE recipes
                SET title = ?, description = ?, ingredients_json = ?, steps_json = ?, updated_at = ?
                WHERE id = ?
                ''',
                (title, description, json.dumps(ingredients), json.dumps(steps), now, recipe_id)
            )
            db.commit()
            flash('Recipe updated successfully.')
            return redirect(url_for('recipe_detail', recipe_id=recipe_id))

    ingredients = json.loads(recipe['ingredients_json'])
    steps = json.loads(recipe['steps_json'])
    return render_template('recipe_form.html', recipe=recipe, ingredients=ingredients, steps=steps)


@app.route('/signup', methods=['GET', 'POST'])
def signup():
    if g.user:
        return redirect(url_for('index'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        db = get_db()
        error = None

        if not username or not email or not password:
            error = 'All fields are required.'
        elif password != confirm_password:
            error = 'Passwords do not match.'
        elif db.execute('SELECT id FROM users WHERE username = ?', (username,)).fetchone():
            error = 'Username already exists.'
        elif db.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone():
            error = 'Email already exists.'
        elif len(password) < 8:
            error = 'Password must be at least 8 characters.'

        if error:
            flash(error)
        else:
            try:
                code = create_or_update_pending_user(username, email, password)
                send_verification_email(email, username, code)
                session['pending_signup_email'] = email
                flash('We sent a 6-digit verification code to your email.')
                return redirect(url_for('verify_signup'))
            except Exception as exc:
                flash(f'Could not send verification email: {exc}')

    return render_template('signup.html')


@app.route('/verify', methods=['GET', 'POST'])
def verify_signup():
    if g.user:
        return redirect(url_for('index'))

    email = session.get('pending_signup_email', '')
    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        code = request.form.get('code', '').strip()

        db = get_db()
        pending_user = db.execute('SELECT * FROM pending_users WHERE email = ?', (email,)).fetchone()

        if pending_user is None:
            flash('No pending signup found for that email. Please sign up again.')
            return redirect(url_for('signup'))

        if parse_iso_datetime(pending_user['expires_at']) < utc_now():
            db.execute('DELETE FROM pending_users WHERE id = ?', (pending_user['id'],))
            db.commit()
            flash('That code expired. Please sign up again to get a new one.')
            return redirect(url_for('signup'))

        if pending_user['verification_code'] != code:
            flash('Invalid verification code.')
            session['pending_signup_email'] = email
            return render_template('verify.html', email=email)

        if db.execute('SELECT id FROM users WHERE username = ?', (pending_user['username'],)).fetchone():
            db.execute('DELETE FROM pending_users WHERE id = ?', (pending_user['id'],))
            db.commit()
            flash('That username is no longer available. Please sign up again.')
            return redirect(url_for('signup'))

        if db.execute('SELECT id FROM users WHERE email = ?', (pending_user['email'],)).fetchone():
            db.execute('DELETE FROM pending_users WHERE id = ?', (pending_user['id'],))
            db.commit()
            flash('That email is already registered. Please log in.')
            return redirect(url_for('login'))

        user_id = create_user_from_pending(pending_user)
        session.clear()
        session['user_id'] = user_id
        flash('Email verified. Your account has been created.')
        return redirect(url_for('index'))

    return render_template('verify.html', email=email)


@app.route('/resend-code', methods=['POST'])
def resend_code():
    if g.user:
        return redirect(url_for('index'))

    email = request.form.get('email', '').strip().lower()
    if not email:
        flash('Missing email address.')
        return redirect(url_for('signup'))

    db = get_db()
    pending_user = db.execute('SELECT * FROM pending_users WHERE email = ?', (email,)).fetchone()
    if pending_user is None:
        flash('No pending signup found for that email. Please sign up again.')
        return redirect(url_for('signup'))

    code = generate_verification_code()
    expires_at = utc_now() + timedelta(minutes=app.config['VERIFICATION_CODE_MINUTES'])
    db.execute(
        'UPDATE pending_users SET verification_code = ?, expires_at = ?, updated_at = ? WHERE email = ?',
        (code, expires_at.isoformat(), utc_now_iso(), email)
    )
    db.commit()

    try:
        send_verification_email(email, pending_user['username'], code)
        session['pending_signup_email'] = email
        flash('A new 6-digit code has been sent.')
    except Exception as exc:
        flash(f'Could not resend verification email: {exc}')

    return redirect(url_for('verify_signup'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if g.user:
        return redirect(url_for('index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE email = ?', (email,)).fetchone()

        if user is None or not check_password_hash(user['password_hash'], password):
            flash('Invalid email or password.')
        else:
            session.clear()
            session['user_id'] = user['id']
            flash('Welcome back!')
            return redirect(url_for('index'))

    return render_template('login.html')


@app.route('/logout')
@login_required
def logout():
    session.clear()
    flash('You have been logged out.')
    return redirect(url_for('login'))


if __name__ == '__main__':
    app.run(debug=True)
