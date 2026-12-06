"""
Digital Library System  (BIT 1073 - Group 7)
Python + Streamlit + SQLite  -> runs in any phone browser.

Run:  streamlit run app.py

Search this file for ">>> CHANGE" to find every place you may want to edit.
"""
import hashlib
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

# =====================================================================
# >>> CHANGE 1: basic settings (name, currency, timezone, defaults)
# =====================================================================
APP_TITLE = "📚 Digital Library System"
CURRENCY = "RM"
TIMEZONE = "Asia/Kuala_Lumpur"
DEFAULT_LOAN_DAYS = 14        # how long a book can be borrowed
DEFAULT_FINE_PER_DAY = 0.50   # fine per overdue day
DEFAULT_MAX_LOANS = 3         # max books one student can borrow at once

# >>> CHANGE 2: first admin account. Log in once, then change the password
# in "My Account". (Do this BEFORE you share the app link with anyone.)
DEFAULT_ADMIN_NAME = "System Admin"
DEFAULT_ADMIN_EMAIL = "admin@library.com"
DEFAULT_ADMIN_PASSWORD = "admin123"

# >>> CHANGE 3: demo data. Set both to False when you want a clean system.
SEED_DEMO_STUDENT = True      # creates student@library.com / student123
SEED_SAMPLE_BOOKS = True

# >>> CHANGE 4: book categories shown in the "Add book" form
CATEGORIES = ["Programming", "Business", "Science", "Fiction", "General"]

# >>> CHANGE 5: database file (it is created automatically)
DB_FILE = Path(__file__).parent / "library.db"

ROLES = ["Student", "Librarian", "Administrator"]

# >>> CHANGE 6: which menu items each role can see
MENUS = {
    "Student": ["Dashboard", "Search Books", "My Loans", "Fines & Reservations", "My Account"],
    "Librarian": ["Dashboard", "Search Books", "Manage Catalog", "Monitor Loans",
                  "Manage Fines", "My Account"],
    "Administrator": ["Dashboard", "Search Books", "Manage Catalog", "Monitor Loans",
                      "Manage Fines", "Manage Users", "Reports", "Settings", "My Account"],
}

# =====================================================================
# Database helpers
# =====================================================================
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    UserID INTEGER PRIMARY KEY AUTOINCREMENT,
    Name TEXT NOT NULL,
    Email TEXT NOT NULL UNIQUE,
    PasswordHash TEXT NOT NULL,
    Salt TEXT NOT NULL,
    UserRole TEXT NOT NULL DEFAULT 'Student'
);
CREATE TABLE IF NOT EXISTS books (
    BookID INTEGER PRIMARY KEY AUTOINCREMENT,
    ISBN TEXT,
    Title TEXT NOT NULL,
    Author TEXT NOT NULL,
    Category TEXT,
    Availability TEXT NOT NULL DEFAULT 'Available',
    EbookURL TEXT
);
CREATE TABLE IF NOT EXISTS borrowing (
    BorrowID INTEGER PRIMARY KEY AUTOINCREMENT,
    UserID INTEGER NOT NULL REFERENCES users(UserID),
    BookID INTEGER NOT NULL REFERENCES books(BookID),
    BorrowDate TEXT NOT NULL,
    DueDate TEXT NOT NULL,
    ReturnDate TEXT,
    ReturnStatus TEXT NOT NULL DEFAULT 'Borrowed'
);
CREATE TABLE IF NOT EXISTS reservation (
    ReservationID INTEGER PRIMARY KEY AUTOINCREMENT,
    UserID INTEGER NOT NULL REFERENCES users(UserID),
    BookID INTEGER NOT NULL REFERENCES books(BookID),
    ReservationDate TEXT NOT NULL,
    ReservationStatus TEXT NOT NULL DEFAULT 'Active'
);
CREATE TABLE IF NOT EXISTS fine (
    FineID INTEGER PRIMARY KEY AUTOINCREMENT,
    UserID INTEGER NOT NULL REFERENCES users(UserID),
    BorrowID INTEGER NOT NULL REFERENCES borrowing(BorrowID),
    FineAmount REAL NOT NULL,
    PaymentStatus TEXT NOT NULL DEFAULT 'Unpaid'
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def run(sql, params=(), fetch=False):
    """Run one SQL statement. fetch=True returns a list of dicts."""
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        cur = conn.execute(sql, params)
        conn.commit()
        return [dict(r) for r in cur.fetchall()] if fetch else cur.lastrowid
    finally:
        conn.close()


def scalar(sql, params=()):
    rows = run(sql, params, fetch=True)
    return (list(rows[0].values())[0] or 0) if rows else 0


def today():
    return datetime.now(ZoneInfo(TIMEZONE)).date()


def get_setting(key, default):
    rows = run("SELECT value FROM settings WHERE key=?", (key,), fetch=True)
    return type(default)(rows[0]["value"]) if rows else default


def set_setting(key, value):
    run("INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


# =====================================================================
# Users and passwords (passwords are hashed, never stored as plain text)
# =====================================================================
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 100_000)
    return digest.hex(), salt


def create_user(name, email, password, role="Student"):
    pw_hash, salt = hash_password(password)
    try:
        run("INSERT INTO users (Name, Email, PasswordHash, Salt, UserRole) VALUES (?,?,?,?,?)",
            (name.strip(), email.strip().lower(), pw_hash, salt, role))
        return True, "Account created."
    except sqlite3.IntegrityError:
        return False, "That email is already registered."


def authenticate(email, password):
    rows = run("SELECT * FROM users WHERE Email=?", (email.strip().lower(),), fetch=True)
    if not rows:
        return None
    user = rows[0]
    pw_hash, _ = hash_password(password, user["Salt"])
    return user if secrets.compare_digest(pw_hash, user["PasswordHash"]) else None


@st.cache_resource
def init_db():
    conn = sqlite3.connect(DB_FILE)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
    if not scalar("SELECT COUNT(*) FROM users"):
        create_user(DEFAULT_ADMIN_NAME, DEFAULT_ADMIN_EMAIL, DEFAULT_ADMIN_PASSWORD, "Administrator")
        if SEED_DEMO_STUDENT:
            create_user("Demo Student", "student@library.com", "student123", "Student")
    if SEED_SAMPLE_BOOKS and not scalar("SELECT COUNT(*) FROM books"):
        samples = [
            ("DEMO-0001", "Python Crash Course", "Eric Matthes", "Programming"),
            ("DEMO-0002", "Clean Code", "Robert C. Martin", "Programming"),
            ("DEMO-0003", "Atomic Habits", "James Clear", "General"),
            ("DEMO-0004", "The Lean Startup", "Eric Ries", "Business"),
            ("DEMO-0005", "A Brief History of Time", "Stephen Hawking", "Science"),
            ("DEMO-0006", "The Alchemist", "Paulo Coelho", "Fiction"),
        ]
        for isbn, title, author, cat in samples:
            run("INSERT INTO books (ISBN, Title, Author, Category) VALUES (?,?,?,?)",
                (isbn, title, author, cat))
    return True


# =====================================================================
# Library logic: borrow, return, reserve, fines
# =====================================================================
def borrow_book(uid, bid):
    t = today()
    book = run("SELECT * FROM books WHERE BookID=?", (bid,), fetch=True)
    if not book:
        return False, "Book not found."
    if book[0]["Availability"] != "Available":
        return False, "This book is not available right now."
    if scalar("SELECT COUNT(*) FROM fine WHERE UserID=? AND PaymentStatus='Unpaid'", (uid,)):
        return False, "Please pay your outstanding fine first."
    if scalar("SELECT COUNT(*) FROM borrowing WHERE UserID=? AND ReturnStatus='Borrowed' "
              "AND DueDate<?", (uid, t.isoformat())):
        return False, "You have an overdue book. Please return it first."
    max_loans = get_setting("max_loans", DEFAULT_MAX_LOANS)
    if scalar("SELECT COUNT(*) FROM borrowing WHERE UserID=? AND ReturnStatus='Borrowed'", (uid,)) >= max_loans:
        return False, f"Loan limit reached ({max_loans} books)."
    queue = run("SELECT * FROM reservation WHERE BookID=? AND ReservationStatus='Active' "
                "ORDER BY ReservationID", (bid,), fetch=True)
    if queue and queue[0]["UserID"] != uid:
        return False, "This book is reserved for another member."
    due = t + timedelta(days=get_setting("loan_days", DEFAULT_LOAN_DAYS))
    run("INSERT INTO borrowing (UserID, BookID, BorrowDate, DueDate, ReturnStatus) "
        "VALUES (?,?,?,?, 'Borrowed')", (uid, bid, t.isoformat(), due.isoformat()))
    run("UPDATE books SET Availability='Borrowed' WHERE BookID=?", (bid,))
    run("UPDATE reservation SET ReservationStatus='Fulfilled' "
        "WHERE UserID=? AND BookID=? AND ReservationStatus='Active'", (uid, bid))
    return True, f"Borrowed! Please return it by {due:%d %b %Y}."


def return_book(borrow_id):
    rows = run("SELECT * FROM borrowing WHERE BorrowID=? AND ReturnStatus='Borrowed'",
               (borrow_id,), fetch=True)
    if not rows:
        return False, "Loan not found."
    loan = rows[0]
    t = today()
    run("UPDATE borrowing SET ReturnDate=?, ReturnStatus='Returned' WHERE BorrowID=?",
        (t.isoformat(), borrow_id))
    run("UPDATE books SET Availability='Available' WHERE BookID=?", (loan["BookID"],))
    late_days = (t - date.fromisoformat(loan["DueDate"])).days
    if late_days > 0:
        amount = round(late_days * get_setting("fine_per_day", DEFAULT_FINE_PER_DAY), 2)
        run("INSERT INTO fine (UserID, BorrowID, FineAmount, PaymentStatus) VALUES (?,?,?, 'Unpaid')",
            (loan["UserID"], borrow_id, amount))
        return True, f"Returned {late_days} day(s) late. Fine: {CURRENCY} {amount:.2f}."
    return True, "Book returned. Thank you!"


def reserve_book(uid, bid):
    if scalar("SELECT COUNT(*) FROM reservation WHERE UserID=? AND BookID=? "
              "AND ReservationStatus='Active'", (uid, bid)):
        return False, "You already reserved this book."
    run("INSERT INTO reservation (UserID, BookID, ReservationDate, ReservationStatus) "
        "VALUES (?,?,?, 'Active')", (uid, bid, today().isoformat()))
    return True, "Reserved! You will be first in line when it is returned."


# =====================================================================
# Small UI helpers
# =====================================================================
def flash(ok, msg):
    st.session_state["flash"] = (ok, msg)


def show_flash():
    item = st.session_state.pop("flash", None)
    if item:
        (st.success if item[0] else st.error)(item[1])


def df(rows):
    return pd.DataFrame(rows)


# =====================================================================
# Pages
# =====================================================================
def page_dashboard(user):
    st.subheader(f"Welcome, {user['Name']} 👋")
    t = today().isoformat()
    if user["UserRole"] == "Student":
        uid = user["UserID"]
        st.metric("Books on loan", scalar(
            "SELECT COUNT(*) FROM borrowing WHERE UserID=? AND ReturnStatus='Borrowed'", (uid,)))
        st.metric("Overdue books", scalar(
            "SELECT COUNT(*) FROM borrowing WHERE UserID=? AND ReturnStatus='Borrowed' AND DueDate<?",
            (uid, t)))
        st.metric("Unpaid fines", f"{CURRENCY} " + f"{scalar('SELECT SUM(FineAmount) FROM fine WHERE UserID=? AND PaymentStatus=?', (uid, 'Unpaid')):.2f}")
    else:
        c1, c2 = st.columns(2)
        c1.metric("Total books", scalar("SELECT COUNT(*) FROM books"))
        c2.metric("Available", scalar("SELECT COUNT(*) FROM books WHERE Availability='Available'"))
        c1.metric("On loan", scalar("SELECT COUNT(*) FROM borrowing WHERE ReturnStatus='Borrowed'"))
        c2.metric("Overdue", scalar(
            "SELECT COUNT(*) FROM borrowing WHERE ReturnStatus='Borrowed' AND DueDate<?", (t,)))
        c1.metric("Members", scalar("SELECT COUNT(*) FROM users WHERE UserRole='Student'"))
        c2.metric("Unpaid fines", f"{CURRENCY} " + f"{scalar('SELECT SUM(FineAmount) FROM fine WHERE PaymentStatus=?', ('Unpaid',)):.2f}")


def page_search(user):
    st.subheader("🔎 Search Books")
    q = st.text_input("Title, author or ISBN")
    cats = ["All"] + [r["Category"] for r in run(
        "SELECT DISTINCT Category FROM books WHERE Category IS NOT NULL ORDER BY Category", fetch=True)]
    cat = st.selectbox("Category", cats)
    sql = "SELECT * FROM books WHERE (Title LIKE ? OR Author LIKE ? OR ISBN LIKE ?)"
    params = [f"%{q}%"] * 3
    if cat != "All":
        sql += " AND Category=?"
        params.append(cat)
    books = run(sql + " ORDER BY Title", params, fetch=True)
    st.caption(f"{len(books)} book(s) found")
    for b in books:
        icon = {"Available": "🟢", "Borrowed": "🔴"}.get(b["Availability"], "⚪")
        with st.expander(f"{icon} {b['Title']} — {b['Author']}"):
            st.write(f"**Category:** {b['Category']}  \n**ISBN:** {b['ISBN']}  \n"
                     f"**Status:** {b['Availability']}  \n**Book ID:** {b['BookID']}")
            if b["EbookURL"]:
                st.link_button("📖 Read online", b["EbookURL"])
            if user["UserRole"] == "Student":
                if b["Availability"] == "Available":
                    if st.button("Borrow", key=f"borrow{b['BookID']}"):
                        flash(*borrow_book(user["UserID"], b["BookID"]))
                        st.rerun()
                elif b["Availability"] == "Borrowed":
                    if st.button("Reserve", key=f"reserve{b['BookID']}"):
                        flash(*reserve_book(user["UserID"], b["BookID"]))
                        st.rerun()


def page_my_loans(user):
    st.subheader("📖 My Loans")
    t = today()
    rate = get_setting("fine_per_day", DEFAULT_FINE_PER_DAY)
    loans = run("SELECT br.*, b.Title, b.Author, b.EbookURL FROM borrowing br "
                "JOIN books b ON b.BookID=br.BookID WHERE br.UserID=? ORDER BY br.BorrowID DESC",
                (user["UserID"],), fetch=True)
    current = [x for x in loans if x["ReturnStatus"] == "Borrowed"]
    if not current:
        st.info("You have no books on loan.")
    for x in current:
        late = (t - date.fromisoformat(x["DueDate"])).days
        with st.container(border=True):
            st.markdown(f"**{x['Title']}**  \n{x['Author']}")
            if late > 0:
                st.error(f"Overdue by {late} day(s). Estimated fine: {CURRENCY} {late * rate:.2f}")
            else:
                st.caption(f"Due {date.fromisoformat(x['DueDate']):%d %b %Y} ({-late} day(s) left)")
            if x["EbookURL"]:
                st.link_button("📖 Read online", x["EbookURL"])
            if st.button("Return book", key=f"ret{x['BorrowID']}"):
                flash(*return_book(x["BorrowID"]))
                st.rerun()
    history = [x for x in loans if x["ReturnStatus"] == "Returned"]
    if history:
        st.markdown("#### History")
        st.dataframe(df(history)[["Title", "BorrowDate", "DueDate", "ReturnDate"]], hide_index=True)


def page_my_fines(user):
    uid = user["UserID"]
    st.subheader("💰 My Fines")
    fines = run("SELECT f.*, b.Title FROM fine f JOIN borrowing br ON br.BorrowID=f.BorrowID "
                "JOIN books b ON b.BookID=br.BookID WHERE f.UserID=? ORDER BY f.FineID DESC",
                (uid,), fetch=True)
    if not fines:
        st.info("No fines. 🎉")
    for f in fines:
        with st.container(border=True):
            st.markdown(f"**{f['Title']}** — {CURRENCY} {f['FineAmount']:.2f} ({f['PaymentStatus']})")
            if f["PaymentStatus"] == "Unpaid":
                # >>> CHANGE 7: this only marks the fine as paid (no real payment).
                if st.button("Pay fine", key=f"pay{f['FineID']}"):
                    run("UPDATE fine SET PaymentStatus='Paid' WHERE FineID=?", (f["FineID"],))
                    flash(True, "Fine paid. Thank you!")
                    st.rerun()

    st.subheader("🔖 My Reservations")
    res = run("SELECT r.*, b.Title FROM reservation r JOIN books b ON b.BookID=r.BookID "
              "WHERE r.UserID=? ORDER BY r.ReservationID DESC", (uid,), fetch=True)
    if not res:
        st.info("No reservations.")
    for r in res:
        with st.container(border=True):
            st.markdown(f"**{r['Title']}** — {r['ReservationStatus']} (since {r['ReservationDate']})")
            if r["ReservationStatus"] == "Active":
                if st.button("Cancel reservation", key=f"cancel{r['ReservationID']}"):
                    run("UPDATE reservation SET ReservationStatus='Cancelled' WHERE ReservationID=?",
                        (r["ReservationID"],))
                    flash(True, "Reservation cancelled.")
                    st.rerun()


def page_catalog(user):
    st.subheader("📚 Manage Catalog")
    tab_add, tab_edit = st.tabs(["➕ Add book", "✏️ Edit / Delete"])
    with tab_add:
        with st.form("add_book", clear_on_submit=True):
            title = st.text_input("Title")
            author = st.text_input("Author")
            isbn = st.text_input("ISBN")
            category = st.selectbox("Category", CATEGORIES)
            url = st.text_input("E-book link (optional)")
            if st.form_submit_button("Save book"):
                if not title.strip() or not author.strip():
                    st.error("Title and author are required.")
                else:
                    run("INSERT INTO books (ISBN, Title, Author, Category, EbookURL) VALUES (?,?,?,?,?)",
                        (isbn.strip(), title.strip(), author.strip(), category, url.strip()))
                    st.success("Book added.")
    with tab_edit:
        books = run("SELECT * FROM books ORDER BY Title", fetch=True)
        if not books:
            st.info("No books yet.")
            return
        opts = {f"#{b['BookID']} {b['Title']}": b for b in books}
        b = opts[st.selectbox("Select a book", list(opts))]
        k = b["BookID"]
        with st.form(f"edit_book_{k}"):
            title = st.text_input("Title", b["Title"], key=f"t{k}")
            author = st.text_input("Author", b["Author"], key=f"a{k}")
            isbn = st.text_input("ISBN", b["ISBN"] or "", key=f"i{k}")
            cat_opts = CATEGORIES if b["Category"] in CATEGORIES else CATEGORIES + [b["Category"]]
            category = st.selectbox("Category", cat_opts, index=cat_opts.index(b["Category"]), key=f"c{k}")
            url = st.text_input("E-book link", b["EbookURL"] or "", key=f"u{k}")
            status_opts = ["Available", "Borrowed", "Unavailable"]
            status = st.selectbox("Status", status_opts, index=status_opts.index(b["Availability"]),
                                  disabled=(b["Availability"] == "Borrowed"), key=f"s{k}")
            c1, c2 = st.columns(2)
            save = c1.form_submit_button("Update")
            delete = c2.form_submit_button("Delete")
        if save:
            run("UPDATE books SET Title=?, Author=?, ISBN=?, Category=?, EbookURL=?, Availability=? "
                "WHERE BookID=?", (title.strip(), author.strip(), isbn.strip(), category, url.strip(), status, k))
            flash(True, "Book updated.")
            st.rerun()
        if delete:
            if b["Availability"] == "Borrowed":
                st.error("This book is currently on loan.")
            else:
                try:
                    run("DELETE FROM books WHERE BookID=?", (k,))
                    flash(True, "Book deleted.")
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("This book has loan history, so it cannot be deleted. "
                             "Set its status to 'Unavailable' instead.")


def page_loans(user):
    st.subheader("📋 Monitor Loans")
    t = today().isoformat()
    view = st.radio("Show", ["Borrowed", "Overdue", "Returned", "All"], horizontal=True)
    sql = ("SELECT br.BorrowID, u.Name AS Member, u.Email, b.Title, br.BorrowDate, br.DueDate, "
           "br.ReturnDate, br.ReturnStatus FROM borrowing br JOIN users u ON u.UserID=br.UserID "
           "JOIN books b ON b.BookID=br.BookID")
    params = []
    if view == "Borrowed":
        sql += " WHERE br.ReturnStatus='Borrowed'"
    elif view == "Overdue":
        sql += " WHERE br.ReturnStatus='Borrowed' AND br.DueDate<?"
        params.append(t)
    elif view == "Returned":
        sql += " WHERE br.ReturnStatus='Returned'"
    rows = run(sql + " ORDER BY br.BorrowID DESC", params, fetch=True)
    if rows:
        st.dataframe(df(rows), hide_index=True)
    else:
        st.info("Nothing to show.")

    st.markdown("#### 📨 Overdue notices")
    overdue = run("SELECT u.Name, u.Email, b.Title, br.DueDate FROM borrowing br "
                  "JOIN users u ON u.UserID=br.UserID JOIN books b ON b.BookID=br.BookID "
                  "WHERE br.ReturnStatus='Borrowed' AND br.DueDate<?", (t,), fetch=True)
    if not overdue:
        st.caption("No overdue books.")
    for o in overdue:
        days = (today() - date.fromisoformat(o["DueDate"])).days
        # >>> CHANGE 8: edit the wording of the overdue notice here.
        st.code(f"Hi {o['Name']}, your book \"{o['Title']}\" was due on {o['DueDate']} "
                f"({days} day(s) ago). Please return it to avoid more fines.", language=None)
        st.caption(f"Copy and send to {o['Email']}")


def page_fines_admin(user):
    st.subheader("💰 Manage Fines")
    fines = run("SELECT f.FineID, u.Name AS Member, b.Title, f.FineAmount, f.PaymentStatus "
                "FROM fine f JOIN users u ON u.UserID=f.UserID JOIN borrowing br ON br.BorrowID=f.BorrowID "
                "JOIN books b ON b.BookID=br.BookID ORDER BY f.FineID DESC", fetch=True)
    if not fines:
        st.info("No fines recorded.")
        return
    st.dataframe(df(fines), hide_index=True)
    unpaid = [f for f in fines if f["PaymentStatus"] == "Unpaid"]
    if unpaid:
        opts = {f"#{f['FineID']} {f['Member']} - {CURRENCY} {f['FineAmount']:.2f}": f["FineID"] for f in unpaid}
        fid = opts[st.selectbox("Select an unpaid fine", list(opts))]
        c1, c2 = st.columns(2)
        if c1.button("Mark as paid"):
            run("UPDATE fine SET PaymentStatus='Paid' WHERE FineID=?", (fid,))
            flash(True, "Marked as paid.")
            st.rerun()
        if c2.button("Waive fine"):
            run("UPDATE fine SET PaymentStatus='Waived' WHERE FineID=?", (fid,))
            flash(True, "Fine waived.")
            st.rerun()


def page_users(user):
    st.subheader("👥 Manage Users")
    tab_list, tab_add = st.tabs(["Users", "➕ Add user"])
    with tab_list:
        users = run("SELECT UserID, Name, Email, UserRole FROM users ORDER BY UserID", fetch=True)
        st.dataframe(df(users), hide_index=True)
        opts = {f"#{u['UserID']} {u['Name']} ({u['Email']})": u for u in users}
        sel = opts[st.selectbox("Select a user", list(opts))]
        k = sel["UserID"]
        with st.form(f"edit_user_{k}"):
            role = st.selectbox("Role", ROLES, index=ROLES.index(sel["UserRole"]), key=f"r{k}")
            new_pw = st.text_input("New password (leave blank to keep)", type="password", key=f"p{k}")
            c1, c2 = st.columns(2)
            save = c1.form_submit_button("Save changes")
            delete = c2.form_submit_button("Delete user")
        if save:
            if k == user["UserID"] and role != sel["UserRole"]:
                st.error("You cannot change your own role.")
            else:
                run("UPDATE users SET UserRole=? WHERE UserID=?", (role, k))
                if new_pw:
                    pw_hash, salt = hash_password(new_pw)
                    run("UPDATE users SET PasswordHash=?, Salt=? WHERE UserID=?", (pw_hash, salt, k))
                flash(True, "User updated.")
                st.rerun()
        if delete:
            if k == user["UserID"]:
                st.error("You cannot delete your own account.")
            else:
                try:
                    run("DELETE FROM users WHERE UserID=?", (k,))
                    flash(True, "User deleted.")
                    st.rerun()
                except sqlite3.IntegrityError:
                    st.error("This user has loan history and cannot be deleted.")
    with tab_add:
        with st.form("add_user", clear_on_submit=True):
            name = st.text_input("Name")
            email = st.text_input("Email")
            pw = st.text_input("Password", type="password")
            role = st.selectbox("Role", ROLES)
            if st.form_submit_button("Create user"):
                if not name.strip() or "@" not in email or len(pw) < 6:
                    st.error("Enter a name, a valid email and a password of 6+ characters.")
                else:
                    ok, msg = create_user(name, email, pw, role)
                    (st.success if ok else st.error)(msg)


def page_reports(user):
    st.subheader("📊 Reports")
    by_cat = run("SELECT b.Category, COUNT(*) AS Borrows FROM borrowing br "
                 "JOIN books b ON b.BookID=br.BookID GROUP BY b.Category", fetch=True)
    if by_cat:
        st.markdown("#### Borrows by category")
        st.bar_chart(df(by_cat).set_index("Category"))
        st.markdown("#### Most borrowed books")
        top = run("SELECT b.Title, COUNT(*) AS Borrows FROM borrowing br JOIN books b ON b.BookID=br.BookID "
                  "GROUP BY b.BookID ORDER BY Borrows DESC LIMIT 5", fetch=True)
        st.dataframe(df(top), hide_index=True)
    else:
        st.info("No borrowing data yet.")
    st.markdown("#### Download reports (CSV)")
    reports = {
        "Borrowing report": "SELECT br.BorrowID, u.Name AS Member, b.Title, br.BorrowDate, br.DueDate, "
                            "br.ReturnDate, br.ReturnStatus FROM borrowing br "
                            "JOIN users u ON u.UserID=br.UserID JOIN books b ON b.BookID=br.BookID",
        "Books report": "SELECT BookID, ISBN, Title, Author, Category, Availability FROM books",
        "Member report": "SELECT UserID, Name, Email, UserRole FROM users",
    }
    for label, sql in reports.items():
        data = df(run(sql, fetch=True))
        st.download_button(f"⬇️ {label}", data.to_csv(index=False).encode(),
                           file_name=f"{label.lower().replace(' ', '_')}.csv", mime="text/csv")


def page_settings(user):
    st.subheader("⚙️ Settings")
    with st.form("settings"):
        days = st.number_input("Loan period (days)", 1, 90, get_setting("loan_days", DEFAULT_LOAN_DAYS))
        rate = st.number_input(f"Fine per overdue day ({CURRENCY})", 0.0, 50.0,
                               float(get_setting("fine_per_day", DEFAULT_FINE_PER_DAY)), step=0.10)
        mx = st.number_input("Max books per student", 1, 20, get_setting("max_loans", DEFAULT_MAX_LOANS))
        if st.form_submit_button("Save settings"):
            set_setting("loan_days", int(days))
            set_setting("fine_per_day", float(rate))
            set_setting("max_loans", int(mx))
            st.success("Settings saved.")

    st.markdown("#### 💾 Backup and restore")
    st.download_button("⬇️ Download backup", DB_FILE.read_bytes(),
                       file_name=f"library_backup_{today()}.db")
    upload = st.file_uploader("Restore from backup (.db file)", type=["db"])
    if upload and st.button("Restore now"):
        DB_FILE.write_bytes(upload.getvalue())
        st.success("Restored. Please refresh the page.")


def page_account(user):
    st.subheader("🙍 My Account")
    st.write(f"**Name:** {user['Name']}  \n**Email:** {user['Email']}  \n**Role:** {user['UserRole']}")
    with st.form("change_pw", clear_on_submit=True):
        old = st.text_input("Current password", type="password")
        new = st.text_input("New password (6+ characters)", type="password")
        again = st.text_input("Repeat new password", type="password")
        if st.form_submit_button("Change password"):
            if not authenticate(user["Email"], old):
                st.error("Current password is wrong.")
            elif len(new) < 6 or new != again:
                st.error("New passwords must match and be at least 6 characters.")
            else:
                pw_hash, salt = hash_password(new)
                run("UPDATE users SET PasswordHash=?, Salt=? WHERE UserID=?", (pw_hash, salt, user["UserID"]))
                st.success("Password changed.")


PAGES = {
    "Dashboard": page_dashboard,
    "Search Books": page_search,
    "My Loans": page_my_loans,
    "Fines & Reservations": page_my_fines,
    "Manage Catalog": page_catalog,
    "Monitor Loans": page_loans,
    "Manage Fines": page_fines_admin,
    "Manage Users": page_users,
    "Reports": page_reports,
    "Settings": page_settings,
    "My Account": page_account,
}


# =====================================================================
# Login / register screen and main app
# =====================================================================
def login_screen():
    st.title(APP_TITLE)
    tab_login, tab_reg = st.tabs(["Log in", "Register"])
    with tab_login:
        with st.form("login"):
            email = st.text_input("Email")
            pw = st.text_input("Password", type="password")
            if st.form_submit_button("Log in"):
                u = authenticate(email, pw)
                if u:
                    st.session_state["uid"] = u["UserID"]
                    st.rerun()
                else:
                    st.error("Invalid email or password.")
    with tab_reg:
        with st.form("register", clear_on_submit=True):
            name = st.text_input("Full name")
            email = st.text_input("Email ")
            pw = st.text_input("Password (6+ characters)", type="password")
            pw2 = st.text_input("Repeat password", type="password")
            if st.form_submit_button("Create account"):
                if not name.strip() or "@" not in email:
                    st.error("Enter your name and a valid email.")
                elif len(pw) < 6 or pw != pw2:
                    st.error("Passwords must match and be at least 6 characters.")
                else:
                    ok, msg = create_user(name, email, pw, "Student")  # self-registration = Student only
                    (st.success if ok else st.error)(msg + (" You can log in now." if ok else ""))


def main():
    st.set_page_config(page_title="Digital Library", page_icon="📚", layout="centered")
    init_db()
    user = None
    if st.session_state.get("uid"):
        rows = run("SELECT * FROM users WHERE UserID=?", (st.session_state["uid"],), fetch=True)
        user = rows[0] if rows else None
    if not user:
        st.session_state.pop("uid", None)
        login_screen()
        return
    with st.sidebar:
        st.markdown(f"**{user['Name']}**")
        st.caption(user["UserRole"])
        page = st.radio("Menu", MENUS[user["UserRole"]])
        if st.button("Log out"):
            st.session_state.clear()
            st.rerun()
    st.title(APP_TITLE)
    show_flash()
    PAGES[page](user)


main()
