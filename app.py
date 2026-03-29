from flask import Flask, render_template, request, redirect, url_for, jsonify
import sqlite3
import os
import json
from datetime import date, datetime, timedelta

app = Flask(__name__)
DATABASE = os.path.join(os.path.dirname(__file__), 'blw.db')

BIG9 = [
    {"name": "Milk",      "emoji": "🥛", "description": "Cow's milk, cheese, yogurt, butter, dairy"},
    {"name": "Eggs",      "emoji": "🥚", "description": "Chicken eggs, baked goods with egg"},
    {"name": "Peanuts",   "emoji": "🥜", "description": "Peanut butter, peanut puffs"},
    {"name": "Tree Nuts", "emoji": "🌰", "description": "Almonds, cashews, walnuts, pecans, pistachios"},
    {"name": "Wheat",     "emoji": "🌾", "description": "Bread, pasta, crackers, cereal"},
    {"name": "Soy",       "emoji": "🫘", "description": "Tofu, edamame, soy sauce, tempeh"},
    {"name": "Fish",      "emoji": "🐟", "description": "Salmon, tuna, tilapia, cod, halibut"},
    {"name": "Shellfish", "emoji": "🦐", "description": "Shrimp, crab, lobster, crawfish"},
    {"name": "Sesame",    "emoji": "🌱", "description": "Sesame seeds, tahini, hummus (added to Big 9 in 2023)"},
]

TEXTURE_STAGES = [
    ("puree",       "Stage 1 — Smooth Puree"),
    ("mash",        "Stage 2 — Thick Mash / Lumpy"),
    ("soft_finger", "Stage 3 — Soft Finger Foods"),
    ("family",      "Stage 4 — Soft Family Foods"),
]

MEAL_TIMES = [
    ("breakfast", "Breakfast"),
    ("lunch",     "Lunch"),
    ("dinner",    "Dinner"),
    ("snack",     "Snack"),
]

REACTION_TYPES = [
    "Hives / welts",
    "Rash / redness",
    "Facial swelling",
    "Lip / tongue swelling",
    "Vomiting",
    "Diarrhea",
    "Runny nose / sneezing",
    "Watery / red eyes",
    "Coughing / wheezing",
    "Anaphylaxis — call 911",
    "Other",
]


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def get_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db():
    db = get_db()
    db.executescript('''
        CREATE TABLE IF NOT EXISTS baby (
            id               INTEGER PRIMARY KEY,
            name             TEXT NOT NULL DEFAULT 'Baby',
            birthdate        DATE,
            feeding_type     TEXT DEFAULT 'breastfed',
            solids_start_date DATE
        );

        CREATE TABLE IF NOT EXISTS allergens (
            id          INTEGER PRIMARY KEY,
            name        TEXT NOT NULL UNIQUE,
            emoji       TEXT DEFAULT '',
            description TEXT,
            sort_order  INTEGER DEFAULT 99,
            is_custom   INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS food_entries (
            id            INTEGER PRIMARY KEY,
            date          DATE NOT NULL,
            meal_time     TEXT,
            foods         TEXT NOT NULL,
            texture_stage TEXT,
            has_iron_rich INTEGER DEFAULT 0,
            notes         TEXT,
            created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS food_allergens (
            id                   INTEGER PRIMARY KEY,
            food_entry_id        INTEGER NOT NULL,
            allergen_id          INTEGER NOT NULL,
            is_new_introduction  INTEGER DEFAULT 0,
            FOREIGN KEY (food_entry_id) REFERENCES food_entries(id) ON DELETE CASCADE,
            FOREIGN KEY (allergen_id)   REFERENCES allergens(id)
        );

        CREATE TABLE IF NOT EXISTS reactions (
            id             INTEGER PRIMARY KEY,
            food_entry_id  INTEGER NOT NULL,
            allergen_id    INTEGER,
            reaction_types TEXT,
            severity       TEXT,
            onset_minutes  INTEGER,
            notes          TEXT,
            created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (food_entry_id) REFERENCES food_entries(id) ON DELETE CASCADE,
            FOREIGN KEY (allergen_id)   REFERENCES allergens(id)
        );

        CREATE TABLE IF NOT EXISTS new_foods (
            id            INTEGER PRIMARY KEY,
            food_entry_id INTEGER,
            food_name     TEXT NOT NULL,
            date          DATE NOT NULL,
            FOREIGN KEY (food_entry_id) REFERENCES food_entries(id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS supplements (
            id               INTEGER PRIMARY KEY,
            date             DATE NOT NULL UNIQUE,
            vitamin_d        INTEGER DEFAULT 0,
            iron_supplement  INTEGER DEFAULT 0
        );
    ''')

    for i, a in enumerate(BIG9):
        db.execute(
            'INSERT OR IGNORE INTO allergens (name, emoji, description, sort_order) VALUES (?, ?, ?, ?)',
            (a["name"], a["emoji"], a["description"], i)
        )

    if not db.execute('SELECT id FROM baby').fetchone():
        db.execute("INSERT INTO baby (name) VALUES ('Baby')")

    db.commit()
    db.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_baby():
    db = get_db()
    row = db.execute('SELECT * FROM baby LIMIT 1').fetchone()
    db.close()
    return dict(row) if row else {}


def calculate_age(birthdate_str):
    if not birthdate_str:
        return None
    try:
        bd = datetime.strptime(birthdate_str, '%Y-%m-%d').date()
        today = date.today()
        months = (today.year - bd.year) * 12 + today.month - bd.month
        if today.day < bd.day:
            months -= 1
        weeks = ((today - bd).days) // 7
        return {"months": months, "weeks": weeks, "birthdate": bd}
    except Exception:
        return None


def days_until_12_months(age):
    if not age or age['months'] >= 12:
        return None
    bd = age['birthdate']
    try:
        target = bd.replace(year=bd.year + 1)
    except ValueError:
        target = bd.replace(year=bd.year + 1, day=28)
    return max(0, (target - date.today()).days)


def get_allergen_status():
    db = get_db()
    allergens = db.execute('SELECT * FROM allergens ORDER BY sort_order, name').fetchall()
    today = date.today()
    result = []

    for a in allergens:
        row = dict(a)
        exp = db.execute('''
            SELECT MAX(fe.date) as last_date, MIN(fe.date) as first_date, COUNT(*) as total
            FROM food_allergens fa
            JOIN food_entries fe ON fa.food_entry_id = fe.id
            WHERE fa.allergen_id = ?
        ''', (a['id'],)).fetchone()

        row['last_exposure']  = exp['last_date']
        row['first_exposure'] = exp['first_date']
        row['total_exposures'] = exp['total'] or 0
        row['reaction_count'] = db.execute(
            'SELECT COUNT(*) FROM reactions WHERE allergen_id = ?', (a['id'],)
        ).fetchone()[0]

        if not row['last_exposure']:
            row['status']    = 'not_introduced'
            row['days_since'] = None
        else:
            last = datetime.strptime(row['last_exposure'], '%Y-%m-%d').date()
            days = (today - last).days
            row['days_since'] = days
            if days <= 3:
                row['status'] = 'on_track'
            elif days <= 6:
                row['status'] = 'due_soon'
            else:
                row['status'] = 'overdue'

        result.append(row)

    db.close()
    return result


def format_date_display(date_str):
    if not date_str:
        return ''
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d').date()
        today = date.today()
        if d == today:
            return 'Today'
        if d == today - timedelta(days=1):
            return 'Yesterday'
        return d.strftime('%b %d')
    except Exception:
        return date_str


app.jinja_env.globals['format_date'] = format_date_display


@app.context_processor
def inject_globals():
    return {'baby': get_baby(), 'today': date.today()}


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route('/')
def dashboard():
    baby = get_baby()
    age = calculate_age(baby.get('birthdate'))
    today_str = date.today().isoformat()
    db = get_db()

    today_entries = db.execute('''
        SELECT fe.*,
               GROUP_CONCAT(DISTINCT a.name) as allergen_names,
               (SELECT COUNT(*) FROM reactions r WHERE r.food_entry_id = fe.id) as reaction_count
        FROM food_entries fe
        LEFT JOIN food_allergens fa ON fe.id = fa.food_entry_id
        LEFT JOIN allergens a ON fa.allergen_id = a.id
        WHERE fe.date = ?
        GROUP BY fe.id
        ORDER BY fe.created_at
    ''', (today_str,)).fetchall()

    today_supp  = db.execute('SELECT * FROM supplements WHERE date = ?', (today_str,)).fetchone()
    iron_today  = db.execute(
        'SELECT COUNT(*) FROM food_entries WHERE date = ? AND has_iron_rich = 1', (today_str,)
    ).fetchone()[0]
    recent_new  = db.execute('''
        SELECT food_name, date FROM new_foods
        WHERE date >= ? ORDER BY date DESC LIMIT 5
    ''', ((date.today() - timedelta(days=3)).isoformat(),)).fetchall()

    db.close()

    allergen_status = get_allergen_status()
    overdue        = [a for a in allergen_status if a['status'] == 'overdue']
    due_soon       = [a for a in allergen_status if a['status'] == 'due_soon']
    not_introduced = [a for a in allergen_status if a['status'] == 'not_introduced']
    d_until_12m    = days_until_12_months(age)

    return render_template('dashboard.html',
        baby=baby, age=age,
        today_entries=[dict(e) for e in today_entries],
        today_supp=dict(today_supp) if today_supp else None,
        iron_today=iron_today,
        recent_new_foods=recent_new,
        allergen_status=allergen_status,
        overdue=overdue, due_soon=due_soon, not_introduced=not_introduced,
        days_until_12m=d_until_12m,
    )


@app.route('/log', methods=['GET', 'POST'])
def log_food():
    if request.method == 'POST':
        db = get_db()
        entry_date    = request.form.get('date', date.today().isoformat())
        meal_time     = request.form.get('meal_time', 'meal')
        foods         = request.form.get('foods', '').strip()
        texture_stage = request.form.get('texture_stage', '')
        has_iron_rich = 1 if request.form.get('has_iron_rich') else 0
        notes         = request.form.get('notes', '').strip()

        cursor = db.execute('''
            INSERT INTO food_entries (date, meal_time, foods, texture_stage, has_iron_rich, notes)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (entry_date, meal_time, foods, texture_stage, has_iron_rich, notes))
        entry_id = cursor.lastrowid

        new_allergen_ids = set(request.form.getlist('new_allergens'))
        for allergen_id in request.form.getlist('allergens'):
            is_new = 1 if allergen_id in new_allergen_ids else 0
            db.execute(
                'INSERT INTO food_allergens (food_entry_id, allergen_id, is_new_introduction) VALUES (?, ?, ?)',
                (entry_id, allergen_id, is_new)
            )

        for food_name in [f.strip() for f in request.form.get('new_foods', '').split('\n') if f.strip()]:
            db.execute(
                'INSERT INTO new_foods (food_entry_id, food_name, date) VALUES (?, ?, ?)',
                (entry_id, food_name, entry_date)
            )

        if request.form.get('has_reaction') == 'yes':
            db.execute('''
                INSERT INTO reactions (food_entry_id, allergen_id, reaction_types, severity, onset_minutes, notes)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                entry_id,
                request.form.get('reaction_allergen_id') or None,
                json.dumps(request.form.getlist('reaction_types')),
                request.form.get('severity', ''),
                int(request.form.get('onset_minutes') or 0) or None,
                request.form.get('reaction_notes', ''),
            ))

        db.commit()
        db.close()
        return redirect(url_for('dashboard'))

    db = get_db()
    allergens = db.execute('SELECT * FROM allergens ORDER BY sort_order').fetchall()
    recent_new = db.execute('''
        SELECT food_name, date FROM new_foods
        WHERE date >= ? ORDER BY date DESC
    ''', ((date.today() - timedelta(days=2)).isoformat(),)).fetchall()
    db.close()

    return render_template('log_food.html',
        allergens=allergens,
        texture_stages=TEXTURE_STAGES,
        meal_times=MEAL_TIMES,
        reaction_types=REACTION_TYPES,
        prefill_date=request.args.get('date', date.today().isoformat()),
        recent_new_foods=recent_new,
    )


@app.route('/allergens')
def allergens_page():
    baby = get_baby()
    age  = calculate_age(baby.get('birthdate'))
    allergen_status = get_allergen_status()

    db = get_db()
    thirty_ago = (date.today() - timedelta(days=30)).isoformat()
    recent_exps = db.execute('''
        SELECT fa.allergen_id, fe.date
        FROM food_allergens fa
        JOIN food_entries fe ON fa.food_entry_id = fe.id
        WHERE fe.date >= ?
        ORDER BY fe.date DESC
    ''', (thirty_ago,)).fetchall()

    # Pull reactions per allergen
    reactions_by_allergen = {}
    all_reactions = db.execute('''
        SELECT r.allergen_id, r.severity, r.reaction_types, r.notes, r.created_at,
               fe.date, fe.foods
        FROM reactions r
        JOIN food_entries fe ON r.food_entry_id = fe.id
        ORDER BY fe.date DESC
    ''').fetchall()
    for r in all_reactions:
        aid = r['allergen_id']
        if aid:
            reactions_by_allergen.setdefault(aid, []).append(dict(r))

    db.close()

    exp_map = {}
    for e in recent_exps:
        exp_map.setdefault(e['allergen_id'], []).append(e['date'])

    for a in allergen_status:
        dates = exp_map.get(a['id'], [])
        a['recent_dates'] = dates
        weeks = [0, 0, 0, 0]
        for d in dates:
            ago = (date.today() - datetime.strptime(d, '%Y-%m-%d').date()).days
            weeks[min(ago // 7, 3)] += 1
        a['weekly_counts'] = weeks
        a['reactions'] = reactions_by_allergen.get(a['id'], [])

    d_until_12m = days_until_12_months(age)

    return render_template('allergens.html',
        baby=baby, age=age, allergen_status=allergen_status,
        days_until_12m=d_until_12m,
    )


@app.route('/history')
def history():
    db = get_db()
    filter_allergen = request.args.get('allergen', '')
    filter_date     = request.args.get('date', '')

    query = '''
        SELECT fe.*,
               GROUP_CONCAT(DISTINCT a.name) as allergen_names,
               (SELECT COUNT(*) FROM reactions r WHERE r.food_entry_id = fe.id) as reaction_count
        FROM food_entries fe
        LEFT JOIN food_allergens fa ON fe.id = fa.food_entry_id
        LEFT JOIN allergens a ON fa.allergen_id = a.id
    '''
    params = []
    where  = []

    if filter_allergen:
        where.append('''EXISTS (
            SELECT 1 FROM food_allergens fa2
            JOIN allergens a2 ON fa2.allergen_id = a2.id
            WHERE fa2.food_entry_id = fe.id AND a2.name = ?
        )''')
        params.append(filter_allergen)
    if filter_date:
        where.append('fe.date = ?')
        params.append(filter_date)

    if where:
        query += ' WHERE ' + ' AND '.join(where)
    query += ' GROUP BY fe.id ORDER BY fe.date DESC, fe.created_at DESC LIMIT 300'

    entries  = db.execute(query, params).fetchall()
    allergens = db.execute('SELECT * FROM allergens ORDER BY sort_order').fetchall()
    db.close()

    grouped = {}
    for e in entries:
        grouped.setdefault(e['date'], []).append(dict(e))

    return render_template('history.html',
        grouped_entries=grouped, allergens=allergens,
        filter_allergen=filter_allergen, filter_date=filter_date,
    )


@app.route('/settings', methods=['GET', 'POST'])
def settings():
    baby = get_baby()
    saved = False
    if request.method == 'POST':
        db = get_db()
        db.execute(
            'UPDATE baby SET name=?, birthdate=?, feeding_type=?, solids_start_date=? WHERE id=?',
            (
                request.form.get('name', 'Baby').strip(),
                request.form.get('birthdate') or None,
                request.form.get('feeding_type', 'breastfed'),
                request.form.get('solids_start_date') or None,
                baby.get('id', 1),
            )
        )
        db.commit()
        db.close()
        baby  = get_baby()
        saved = True

    age = calculate_age(baby.get('birthdate'))
    return render_template('settings.html', baby=baby, age=age, saved=saved)


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------

@app.route('/api/vitamin-d', methods=['POST'])
def toggle_vitamin_d():
    today_str = date.today().isoformat()
    db = get_db()
    existing = db.execute('SELECT * FROM supplements WHERE date = ?', (today_str,)).fetchone()
    if existing:
        new_val = 0 if existing['vitamin_d'] else 1
        db.execute('UPDATE supplements SET vitamin_d = ? WHERE date = ?', (new_val, today_str))
    else:
        db.execute('INSERT INTO supplements (date, vitamin_d) VALUES (?, 1)', (today_str,))
        new_val = 1
    db.commit()
    db.close()
    return jsonify({'vitamin_d': new_val})


@app.route('/api/delete-entry/<int:entry_id>', methods=['POST'])
def delete_entry(entry_id):
    db = get_db()
    db.execute('DELETE FROM food_entries WHERE id = ?', (entry_id,))
    db.commit()
    db.close()
    return jsonify({'success': True})


@app.route('/api/entry/<int:entry_id>')
def get_entry(entry_id):
    db = get_db()
    entry = db.execute('SELECT * FROM food_entries WHERE id = ?', (entry_id,)).fetchone()
    if not entry:
        return jsonify({'error': 'Not found'}), 404
    allergens = db.execute('''
        SELECT fa.allergen_id, fa.is_new_introduction, a.name, a.emoji
        FROM food_allergens fa JOIN allergens a ON fa.allergen_id = a.id
        WHERE fa.food_entry_id = ?
    ''', (entry_id,)).fetchall()
    reactions = db.execute('SELECT * FROM reactions WHERE food_entry_id = ?', (entry_id,)).fetchall()
    new_foods = db.execute('SELECT * FROM new_foods WHERE food_entry_id = ?', (entry_id,)).fetchall()
    db.close()
    return jsonify({
        'entry':     dict(entry),
        'allergens': [dict(a) for a in allergens],
        'reactions': [dict(r) for r in reactions],
        'new_foods': [dict(f) for f in new_foods],
    })


if __name__ == '__main__':
    init_db()
    # Accessible on your home network: http://<your-local-ip>:5000
    app.run(host='0.0.0.0', port=5000, debug=False)
