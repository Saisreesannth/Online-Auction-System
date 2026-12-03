import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = 'super_secret_auction_key_change_in_production'
DATABASE = 'auction.db'


def get_db_connection():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    # Users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL
        )
    ''')

    # Auction Items table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            starting_bid REAL NOT NULL,
            current_bid REAL NOT NULL,
            end_time TEXT NOT NULL,
            seller_id INTEGER NOT NULL,
            winner_id INTEGER,
            status TEXT DEFAULT 'active',
            FOREIGN KEY (seller_id) REFERENCES users (id),
            FOREIGN KEY (winner_id) REFERENCES users (id)
        )
    ''')

    # Bids table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS bids (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            timestamp TEXT NOT NULL,
            FOREIGN KEY (item_id) REFERENCES items (id),
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')

    conn.commit()
    conn.close()


def check_and_close_expired_auctions():
    """Automatically closes expired auctions and assigns the highest bidder as winner."""
    conn = get_db_connection()
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    active_items = conn.execute(
        "SELECT * FROM items WHERE status = 'active' AND end_time <= ?",
        (now_str,)
    ).fetchall()

    for item in active_items:
        highest_bid = conn.execute(
            "SELECT user_id FROM bids WHERE item_id = ? ORDER BY amount DESC, timestamp ASC LIMIT 1",
            (item['id'],)
        ).fetchone()

        winner_id = highest_bid['user_id'] if highest_bid else None

        conn.execute(
            "UPDATE items SET status = 'closed', winner_id = ? WHERE id = ?",
            (winner_id, item['id'])
        )

    conn.commit()
    conn.close()


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('Please log in to access this page.', 'error')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


@app.route('/')
def index():
    check_and_close_expired_auctions()
    conn = get_db_connection()
    items = conn.execute('''
        SELECT items.*, users.username AS seller_name, winners.username AS winner_name
        FROM items
        JOIN users ON items.seller_id = users.id
        LEFT JOIN users AS winners ON items.winner_id = winners.id
        ORDER BY items.status ASC, items.end_time ASC
    ''').fetchall()
    conn.close()
    return render_template('index.html', items=items)


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form['username'].strip()
        email = request.form['email'].strip()
        password = request.form['password']

        if not username or not email or not password:
            flash('All fields are required.', 'error')
            return redirect(url_for('register'))

        password_hash = generate_password_hash(password)
        conn = get_db_connection()
        try:
            conn.execute(
                'INSERT INTO users (username, email, password_hash) VALUES (?, ?, ?)',
                (username, email, password_hash)
            )
            conn.commit()
            flash('Registration successful! Please log in.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Username or email already exists.', 'error')
        finally:
            conn.close()

    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']

        conn = get_db_connection()
        user = conn.execute('SELECT * FROM users WHERE username = ?', (username,)).fetchone()
        conn.close()

        if user and check_password_hash(user['password_hash'], password):
            session['user_id'] = user['id']
            session['username'] = user['username']
            flash(f'Welcome back, {user["username"]}!', 'success')
            return redirect(url_for('index'))
        else:
            flash('Invalid username or password.', 'error')

    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('You have been logged out.', 'success')
    return redirect(url_for('index'))


@app.route('/create', methods=['GET', 'POST'])
@login_required
def create_item():
    if request.method == 'POST':
        title = request.form['title'].strip()
        description = request.form['description'].strip()
        starting_bid = float(request.form['starting_bid'])
        duration_minutes = int(request.form['duration'])

        end_time = (datetime.now() + timedelta(minutes=duration_minutes)).strftime('%Y-%m-%d %H:%M:%S')

        conn = get_db_connection()
        conn.execute('''
            INSERT INTO items (title, description, starting_bid, current_bid, end_time, seller_id)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (title, description, starting_bid, starting_bid, end_time, session['user_id']))
        conn.commit()
        conn.close()

        flash('Auction item listed successfully!', 'success')
        return redirect(url_for('index'))

    return render_template('create_item.html')


@app.route('/item/<int:item_id>', methods=['GET', 'POST'])
def item_detail(item_id):
    check_and_close_expired_auctions()
    conn = get_db_connection()

    item = conn.execute('''
        SELECT items.*, users.username AS seller_name, winners.username AS winner_name
        FROM items
        JOIN users ON items.seller_id = users.id
        LEFT JOIN users AS winners ON items.winner_id = winners.id
        WHERE items.id = ?
    ''', (item_id,)).fetchone()

    if not item:
        conn.close()
        flash('Item not found.', 'error')
        return redirect(url_for('index'))

    if request.method == 'POST':
        if 'user_id' not in session:
            conn.close()
            flash('You must be logged in to place a bid.', 'error')
            return redirect(url_for('login'))

        if item['status'] != 'active':
            conn.close()
            flash('This auction has already ended.', 'error')
            return redirect(url_for('item_detail', item_id=item_id))

        if item['seller_id'] == session['user_id']:
            conn.close()
            flash('You cannot bid on your own item.', 'error')
            return redirect(url_for('item_detail', item_id=item_id))

        try:
            bid_amount = float(request.form['bid_amount'])
        except ValueError:
            conn.close()
            flash('Invalid bid amount.', 'error')
            return redirect(url_for('item_detail', item_id=item_id))

        if bid_amount <= item['current_bid']:
            conn.close()
            flash(f'Your bid must be higher than the current bid (${item["current_bid"]:.2f}).', 'error')
            return redirect(url_for('item_detail', item_id=item_id))

        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        conn.execute(
            'INSERT INTO bids (item_id, user_id, amount, timestamp) VALUES (?, ?, ?, ?)',
            (item_id, session['user_id'], bid_amount, now_str)
        )
        conn.execute(
            'UPDATE items SET current_bid = ? WHERE id = ?',
            (bid_amount, item_id)
        )
        conn.commit()
        flash('Bid placed successfully!', 'success')
        conn.close()
        return redirect(url_for('item_detail', item_id=item_id))

    bids = conn.execute('''
        SELECT bids.*, users.username
        FROM bids
        JOIN users ON bids.user_id = users.id
        WHERE bids.item_id = ?
        ORDER BY bids.amount DESC, bids.timestamp ASC
    ''', (item_id,)).fetchall()

    conn.close()
    return render_template('item_detail.html', item=item, bids=bids)


if __name__ == '__main__':
    init_db()
    app.run(debug=True)