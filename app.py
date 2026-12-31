import os, secrets, hashlib, hmac, csv, io
from pathlib import Path
from datetime import datetime, date
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort, send_file
import pyodbc
import qrcode

BASE = Path(__file__).resolve().parent
QR_DIR = BASE / 'static' / 'generated_qr'
QR_DIR.mkdir(parents=True, exist_ok=True)
app = Flask(__name__)
app.secret_key = os.environ.get('CAMPUSATTEND_SECRET_KEY') or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax', PERMANENT_SESSION_LIFETIME=60*60*8, MAX_CONTENT_LENGTH=2*1024*1024)
SERVER = os.environ.get('CAMPUSATTEND_SQL_SERVER', r'DESKTOP-CS0T3J9')
DATABASE = os.environ.get('CAMPUSATTEND_DATABASE', 'CampusAttendanceDB')
DRIVER = os.environ.get('CAMPUSATTEND_ODBC_DRIVER', 'ODBC Driver 17 for SQL Server')


def db_connect():
    cs = f'DRIVER={{{DRIVER}}};SERVER={{{SERVER}}};DATABASE={{{DATABASE}}};Trusted_Connection=yes;Encrypt=yes;TrustServerCertificate=yes;'
    return pyodbc.connect(cs)


def pw_hash(password):
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 260000).hex()
    return f'pbkdf2_sha256${salt}${digest}'


def pw_check(stored, password):
    try:
        alg, salt, expected = stored.split('$', 2)
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 260000).hex()
        return alg == 'pbkdf2_sha256' and hmac.compare_digest(actual, expected)
    except (ValueError, AttributeError, TypeError):
        return False


def init_db():
    with db_connect() as db:
        c = db.cursor()
        c.execute('''
        IF OBJECT_ID('dbo.users','U') IS NULL CREATE TABLE dbo.users(
          user_id INT IDENTITY PRIMARY KEY, full_name NVARCHAR(150) NOT NULL,
          email NVARCHAR(255) NOT NULL UNIQUE, password_hash NVARCHAR(500) NOT NULL,
          role NVARCHAR(20) NOT NULL, registration_date DATETIME2 NOT NULL DEFAULT SYSDATETIME());
        IF OBJECT_ID('dbo.activities','U') IS NULL CREATE TABLE dbo.activities(
          activity_id INT IDENTITY PRIMARY KEY, activity_name NVARCHAR(200) NOT NULL,
          description NVARCHAR(MAX) NULL, activity_type NVARCHAR(60) NOT NULL DEFAULT 'Other',
          activity_date DATE NOT NULL, start_time TIME NOT NULL, end_time TIME NOT NULL,
          venue NVARCHAR(200) NOT NULL, participation_hours DECIMAL(5,2) NOT NULL DEFAULT 0,
          is_active BIT NOT NULL DEFAULT 1, created_by INT NULL, created_at DATETIME2 NOT NULL DEFAULT SYSDATETIME());
        IF OBJECT_ID('dbo.qr_tokens','U') IS NULL CREATE TABLE dbo.qr_tokens(
          qr_id INT IDENTITY PRIMARY KEY, activity_id INT NOT NULL UNIQUE,
          token NVARCHAR(200) NOT NULL UNIQUE, created_at DATETIME2 NOT NULL DEFAULT SYSDATETIME());
        IF OBJECT_ID('dbo.attendance','U') IS NULL CREATE TABLE dbo.attendance(
          attendance_id INT IDENTITY PRIMARY KEY, student_id INT NOT NULL, activity_id INT NOT NULL,
          qr_id INT NULL, attendance_date DATETIME2 NOT NULL DEFAULT SYSDATETIME(),
          attendance_status NVARCHAR(20) NOT NULL DEFAULT 'PRESENT', attendance_method NVARCHAR(30) NOT NULL DEFAULT 'QR Code');
        IF OBJECT_ID('dbo.external_participants','U') IS NULL CREATE TABLE dbo.external_participants(
          participant_id INT IDENTITY PRIMARY KEY, activity_id INT NOT NULL,
          participant_name NVARCHAR(150) NOT NULL, organisation NVARCHAR(200) NOT NULL,
          email NVARCHAR(255) NOT NULL, contact_number NVARCHAR(30) NOT NULL,
          participation_status NVARCHAR(20) NOT NULL DEFAULT 'REGISTERED',
          attendance_date DATETIME2 NULL, created_at DATETIME2 NOT NULL DEFAULT SYSDATETIME());
        IF OBJECT_ID('dbo.feedback','U') IS NULL CREATE TABLE dbo.feedback(
          feedback_id INT IDENTITY PRIMARY KEY, activity_id INT NOT NULL,
          user_id INT NULL, participant_id INT NULL, rating INT NOT NULL,
          comments NVARCHAR(1000) NULL, feedback_date DATETIME2 NOT NULL DEFAULT SYSDATETIME());
        ''')
        # Safe additive migration for databases created by earlier CampusAttend versions.
        migrations = [
          ("dbo.users", "registration_date", "DATETIME2 NULL"),
          ("dbo.activities", "activity_type", "NVARCHAR(60) NOT NULL CONSTRAINT DF_activities_type DEFAULT 'Other'"),
          ("dbo.activities", "participation_hours", "DECIMAL(5,2) NOT NULL CONSTRAINT DF_activities_hours DEFAULT 0"),
          ("dbo.activities", "created_by", "INT NULL"),
          ("dbo.attendance", "qr_id", "INT NULL"),
          ("dbo.attendance", "attendance_method", "NVARCHAR(30) NOT NULL CONSTRAINT DF_attendance_method DEFAULT 'QR Code'"),
          ("dbo.external_participants", "activity_id", "INT NULL"),
          ("dbo.external_participants", "participation_status", "NVARCHAR(20) NOT NULL CONSTRAINT DF_ext_status DEFAULT 'REGISTERED'"),
          ("dbo.external_participants", "attendance_date", "DATETIME2 NULL"),
        ]
        for table, col, definition in migrations:
            # Table/column/definition values come only from the fixed migration list above.
            # Avoid nesting DEFAULT string literals inside EXEC('...'), which breaks
            # when a definition contains values such as DEFAULT 'Other'.
            c.execute(
                f"IF COL_LENGTH(N'{table}', N'{col}') IS NULL "
                f"ALTER TABLE {table} ADD {col} {definition}"
            )
        # Activity-wise guest registration: remove a legacy global email-only unique
        # constraint/index so the same visitor can register for different activities.
        c.execute("""
          SELECT i.name, i.is_unique_constraint, col.name AS column_name
          FROM sys.indexes i
          JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id AND ic.key_ordinal>0
          JOIN sys.columns col ON col.object_id=ic.object_id AND col.column_id=ic.column_id
          WHERE i.object_id=OBJECT_ID('dbo.external_participants') AND i.is_unique=1 AND i.is_primary_key=0
          ORDER BY i.name, ic.key_ordinal
        """)
        old_email_indexes = {}
        for idx in c.fetchall():
            old_email_indexes.setdefault((idx.name, idx.is_unique_constraint), []).append(idx.column_name.lower())
        for (index_name, is_constraint), key_columns in old_email_indexes.items():
            if key_columns == ['email']:
                safe_name = index_name.replace(']', ']]')
                if is_constraint:
                    c.execute(f'ALTER TABLE dbo.external_participants DROP CONSTRAINT [{safe_name}]')
                else:
                    c.execute(f'DROP INDEX [{safe_name}] ON dbo.external_participants')
        # Ensure relationships on fresh databases; duplicate/legacy constraints are not recreated.
        for name, sql in [
          ('FK_activities_creator', "ALTER TABLE dbo.activities ADD CONSTRAINT FK_activities_creator FOREIGN KEY(created_by) REFERENCES dbo.users(user_id)"),
          ('FK_qr_activity', "ALTER TABLE dbo.qr_tokens ADD CONSTRAINT FK_qr_activity FOREIGN KEY(activity_id) REFERENCES dbo.activities(activity_id)"),
          ('FK_att_student', "ALTER TABLE dbo.attendance ADD CONSTRAINT FK_att_student FOREIGN KEY(student_id) REFERENCES dbo.users(user_id)"),
          ('FK_att_activity', "ALTER TABLE dbo.attendance ADD CONSTRAINT FK_att_activity FOREIGN KEY(activity_id) REFERENCES dbo.activities(activity_id)"),
          ('FK_ext_activity', "ALTER TABLE dbo.external_participants ADD CONSTRAINT FK_ext_activity FOREIGN KEY(activity_id) REFERENCES dbo.activities(activity_id)"),
          ('FK_feedback_activity', "ALTER TABLE dbo.feedback ADD CONSTRAINT FK_feedback_activity FOREIGN KEY(activity_id) REFERENCES dbo.activities(activity_id)"),
          ('FK_feedback_user', "ALTER TABLE dbo.feedback ADD CONSTRAINT FK_feedback_user FOREIGN KEY(user_id) REFERENCES dbo.users(user_id)"),
          ('FK_feedback_participant', "ALTER TABLE dbo.feedback ADD CONSTRAINT FK_feedback_participant FOREIGN KEY(participant_id) REFERENCES dbo.external_participants(participant_id)"),
        ]:
            c.execute("IF NOT EXISTS(SELECT 1 FROM sys.foreign_keys WHERE name=?) " + sql, name)
        # Legacy external rows had no activity link; leave them visible but not scannable per activity.
        c.execute("IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE name='UX_att_student_activity' AND object_id=OBJECT_ID('dbo.attendance')) CREATE UNIQUE INDEX UX_att_student_activity ON dbo.attendance(student_id,activity_id)")
        c.execute("IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE name='UX_external_activity_email' AND object_id=OBJECT_ID('dbo.external_participants')) CREATE UNIQUE INDEX UX_external_activity_email ON dbo.external_participants(activity_id,email) WHERE activity_id IS NOT NULL")
        c.execute("IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE name='UX_feedback_student' AND object_id=OBJECT_ID('dbo.feedback')) CREATE UNIQUE INDEX UX_feedback_student ON dbo.feedback(activity_id,user_id) WHERE user_id IS NOT NULL")
        c.execute("IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE name='UX_feedback_external' AND object_id=OBJECT_ID('dbo.feedback')) CREATE UNIQUE INDEX UX_feedback_external ON dbo.feedback(activity_id,participant_id) WHERE participant_id IS NOT NULL")
        c.execute("IF NOT EXISTS(SELECT 1 FROM sys.check_constraints WHERE name='CK_feedback_one_submitter') AND NOT EXISTS(SELECT 1 FROM dbo.feedback WHERE NOT ((user_id IS NULL AND participant_id IS NOT NULL) OR (user_id IS NOT NULL AND participant_id IS NULL))) ALTER TABLE dbo.feedback ADD CONSTRAINT CK_feedback_one_submitter CHECK ((user_id IS NULL AND participant_id IS NOT NULL) OR (user_id IS NOT NULL AND participant_id IS NULL))")
        c.execute("SELECT user_id FROM dbo.users WHERE email='admin@campusattend.local'")
        if not c.fetchone(): c.execute("INSERT dbo.users(full_name,email,password_hash,role) VALUES(?,?,?,'admin')", 'CampusAttend Admin','admin@campusattend.local',pw_hash('Admin@123'))
        db.commit()


def csrf_token():
    if '_csrf' not in session: session['_csrf'] = secrets.token_urlsafe(24)
    return session['_csrf']

@app.context_processor
def inject_globals(): return {'csrf_token': csrf_token, 'current_user': session.get('full_name'), 'current_role': session.get('role')}

@app.before_request
def protect_post():
    if request.method == 'POST':
        sent = request.form.get('_csrf_token', '')
        if not sent or not hmac.compare_digest(sent, session.get('_csrf', '')): abort(400)


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not session.get('user_id'): flash('Please log in to continue.', 'warning'); return redirect(url_for('login'))
        return fn(*a, **kw)
    return wrapper

def role_required(role):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*a, **kw):
            if session.get('role') != role: abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco

def activity_by_token(token):
    with db_connect() as db:
        c=db.cursor(); c.execute('''SELECT a.activity_id,a.activity_name,a.description,a.activity_type,a.activity_date,a.start_time,a.end_time,a.venue,a.participation_hours,a.is_active,q.qr_id FROM dbo.qr_tokens q JOIN dbo.activities a ON a.activity_id=q.activity_id WHERE q.token=?''',token); return c.fetchone()

def public_url(path):
    base=os.environ.get('CAMPUSATTEND_PUBLIC_URL', request.url_root.rstrip('/')).rstrip('/')
    return base + path

def create_qr(activity_id, token):
    target=public_url(url_for('scan_activity',token=token))
    name=f'activity_{activity_id}.png'; qrcode.make(target).save(QR_DIR/name); return name,target

@app.route('/')
def home():
    with db_connect() as db:
        c=db.cursor(); c.execute("SELECT TOP 6 activity_id,activity_name,activity_type,activity_date,start_time,venue FROM dbo.activities WHERE is_active=1 AND activity_date>=CAST(GETDATE() AS DATE) ORDER BY activity_date,start_time"); upcoming=c.fetchall()
    return render_template('home.html',upcoming=upcoming)

@app.route('/register',methods=['GET','POST'])
def register():
    if request.method=='POST':
        name=request.form.get('full_name','').strip(); email=request.form.get('email','').strip().lower(); pw=request.form.get('password','')
        if not name or not email or len(pw)<8: flash('Enter your name, valid email and password of at least 8 characters.','error')
        else:
            try:
                with db_connect() as db:
                    c=db.cursor(); c.execute("INSERT dbo.users(full_name,email,password_hash,role) VALUES(?,?,?,'student')",name,email,pw_hash(pw)); db.commit()
                flash('Student account created. You can now log in.','success'); return redirect(url_for('login'))
            except pyodbc.IntegrityError: flash('This email is already registered. Please log in.','error')
    return render_template('register.html')

@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        email=request.form.get('email','').strip().lower(); pw=request.form.get('password',''); role=request.form.get('role','student')
        with db_connect() as db:
            c=db.cursor(); c.execute('SELECT user_id,full_name,email,password_hash,role FROM dbo.users WHERE email=? AND role=?',email,role); row=c.fetchone()
        if row and pw_check(row.password_hash,pw):
            session.clear(); session.permanent=True; session.update(user_id=row.user_id,full_name=row.full_name,email=row.email,role=row.role); flash(f'Welcome, {row.full_name}.','success'); return redirect(url_for('dashboard'))
        flash('Invalid email, password or role.','error')
    return render_template('login.html')

@app.route('/dashboard')
@login_required
def dashboard(): return redirect(url_for('admin_dashboard' if session['role']=='admin' else 'student_dashboard'))

@app.route('/logout')
def logout(): session.clear(); flash('You have been logged out.','success'); return redirect(url_for('home'))

@app.route('/student')
@role_required('student')
def student_dashboard():
    with db_connect() as db:
        c=db.cursor(); c.execute("SELECT activity_id,activity_name,activity_type,activity_date,start_time,end_time,venue FROM dbo.activities WHERE is_active=1 AND activity_date>=CAST(GETDATE() AS DATE) ORDER BY activity_date,start_time"); upcoming=c.fetchall()
        c.execute('''SELECT ac.activity_id,ac.activity_name,ac.activity_date,ac.venue,at.attendance_date,at.attendance_status FROM dbo.attendance at JOIN dbo.activities ac ON ac.activity_id=at.activity_id WHERE at.student_id=? ORDER BY at.attendance_date DESC''',session['user_id']); history=c.fetchall()
    return render_template('student_dashboard.html',upcoming=upcoming,history=history,attendance_count=len(history),upcoming_count=len(upcoming))

@app.route('/admin')
@role_required('admin')
def admin_dashboard():
    with db_connect() as db:
        c=db.cursor(); c.execute('SELECT COUNT(*) FROM dbo.activities'); activities=c.fetchone()[0]; c.execute("SELECT COUNT(*) FROM dbo.users WHERE role='student'"); students=c.fetchone()[0]; c.execute('SELECT COUNT(*) FROM dbo.attendance'); student_scans=c.fetchone()[0]; c.execute("SELECT COUNT(*) FROM dbo.external_participants WHERE activity_id IS NOT NULL"); visitors=c.fetchone()[0]
        c.execute('SELECT TOP 6 activity_id,activity_name,activity_type,activity_date,venue,is_active FROM dbo.activities ORDER BY created_at DESC'); recent=c.fetchall()
        c.execute('SELECT activity_type,COUNT(*) AS total FROM dbo.activities GROUP BY activity_type ORDER BY total DESC'); activity_types=c.fetchall()
        c.execute("SELECT COUNT(*) FROM dbo.external_participants WHERE participation_status='PRESENT'"); visitor_scans=c.fetchone()[0]
    return render_template('admin_dashboard.html',activities=activities,students=students,student_scans=student_scans,visitors=visitors,recent=recent,activity_types=activity_types,visitor_scans=visitor_scans)

@app.route('/admin/activities')
@role_required('admin')
def manage_activities():
    with db_connect() as db:
        c=db.cursor(); c.execute('''SELECT a.activity_id,a.activity_name,a.activity_type,a.activity_date,a.start_time,a.end_time,a.venue,a.is_active, q.token FROM dbo.activities a LEFT JOIN dbo.qr_tokens q ON q.activity_id=a.activity_id ORDER BY a.activity_date DESC'''); rows=c.fetchall()
    return render_template('activities_admin.html',activities=rows)

@app.route('/admin/activities/new',methods=['GET','POST'])
@app.route('/admin/activities/<int:activity_id>/edit',methods=['GET','POST'])
@role_required('admin')
def activity_form(activity_id=None):
    item=None
    if activity_id:
        with db_connect() as db:
            c=db.cursor(); c.execute('SELECT activity_id,activity_name,description,activity_type,activity_date,start_time,end_time,venue,participation_hours,is_active FROM dbo.activities WHERE activity_id=?',activity_id); item=c.fetchone()
        if not item: abort(404)
    if request.method=='POST':
        name=request.form.get('activity_name','').strip(); desc=request.form.get('description','').strip(); typ=request.form.get('activity_type','Other'); venue=request.form.get('venue','').strip()
        try:
            day=datetime.strptime(request.form.get('activity_date',''),'%Y-%m-%d').date(); start=datetime.strptime(request.form.get('start_time',''),'%H:%M').time(); end=datetime.strptime(request.form.get('end_time',''),'%H:%M').time(); hours=float(request.form.get('participation_hours','0'))
            if not name or not venue or end<=start or not 0<=hours<=999.99: raise ValueError
        except ValueError: flash('Check required fields, time range and participation hours.','error'); return render_template('activity_form.html',activity=item)
        with db_connect() as db:
            c=db.cursor()
            if activity_id: c.execute('UPDATE dbo.activities SET activity_name=?,description=?,activity_type=?,activity_date=?,start_time=?,end_time=?,venue=?,participation_hours=?,is_active=? WHERE activity_id=?',name,desc,typ,day,start,end,venue,hours,1 if request.form.get('is_active') else 0,activity_id)
            else: c.execute('INSERT dbo.activities(activity_name,description,activity_type,activity_date,start_time,end_time,venue,participation_hours,created_by) OUTPUT INSERTED.activity_id VALUES(?,?,?,?,?,?,?,?,?)',name,desc,typ,day,start,end,venue,hours,session['user_id']); activity_id=c.fetchone()[0]
            db.commit()
        flash('Activity saved successfully.','success'); return redirect(url_for('activity_qr',activity_id=activity_id))
    return render_template('activity_form.html',activity=item)

@app.route('/admin/activities/<int:activity_id>/qr',methods=['GET','POST'])
@role_required('admin')
def activity_qr(activity_id):
    with db_connect() as db:
        c=db.cursor(); c.execute('SELECT activity_id,activity_name,activity_date,is_active FROM dbo.activities WHERE activity_id=?',activity_id); activity=c.fetchone()
        if not activity: abort(404)
        c.execute('SELECT qr_id,token FROM dbo.qr_tokens WHERE activity_id=?',activity_id); qr=c.fetchone()
        if request.method=='POST':
            token=secrets.token_urlsafe(32)
            if qr: c.execute('UPDATE dbo.qr_tokens SET token=?,created_at=SYSDATETIME() WHERE activity_id=?',token,activity_id)
            else: c.execute('INSERT dbo.qr_tokens(activity_id,token) VALUES(?,?)',activity_id,token)
            db.commit(); qr=type('QR',(),{'token':token})()
    if qr:
        image_name,scan_url=create_qr(activity_id,qr.token)
        register_url=public_url(url_for('external_register',token=qr.token))
        reg_name=f'registration_{activity_id}.png'; qrcode.make(register_url).save(QR_DIR/reg_name)
    else: image_name=scan_url=register_url=reg_name=None
    return render_template('qr.html',activity=activity,qr=qr,image_name=image_name,scan_url=scan_url,register_url=register_url,reg_name=reg_name)

@app.route('/external/register/<token>',methods=['GET','POST'])
def external_register(token):
    activity=activity_by_token(token)
    if not activity or not activity.is_active: abort(404)
    if request.method=='POST':
        name=request.form.get('participant_name','').strip(); org=request.form.get('organisation','').strip(); email=request.form.get('email','').strip().lower(); phone=request.form.get('contact_number','').strip()
        if not all([name,org,email,phone]): flash('Please complete all participant details.','error')
        else:
            try:
                with db_connect() as db:
                    c=db.cursor(); c.execute('INSERT dbo.external_participants(activity_id,participant_name,organisation,email,contact_number) OUTPUT INSERTED.participant_id VALUES(?,?,?,?,?)',activity.activity_id,name,org,email,phone); pid=c.fetchone()[0]; db.commit()
                session['external_participant_id']=pid; session['external_activity_id']=activity.activity_id
                flash('Registration successful. Now scan the activity attendance QR code at the event.','success'); return redirect(url_for('external_registered',token=token))
            except pyodbc.IntegrityError:
                with db_connect() as db:
                    c=db.cursor(); c.execute('SELECT participant_id FROM dbo.external_participants WHERE activity_id=? AND email=?',activity.activity_id,email); existing=c.fetchone()
                if existing:
                    session['external_participant_id']=existing.participant_id; session['external_activity_id']=activity.activity_id
                    flash('You are already registered for this activity. Continue to the attendance QR scan.','info'); return redirect(url_for('external_registered',token=token))
                flash('Could not complete registration. Please check the details.','error')
    return render_template('external_register.html',activity=activity)

@app.route('/external/registered/<token>')
def external_registered(token):
    activity=activity_by_token(token)
    if not activity: abort(404)
    return render_template('external_registered.html',activity=activity,token=token)

@app.route('/scan/<token>',methods=['GET','POST'])
def scan_activity(token):
    activity=activity_by_token(token)
    if not activity or not activity.is_active: abort(404)
    if session.get('role')=='student':
        if request.method=='POST':
            now=datetime.now(); today=now.date()
            if today!=activity.activity_date or now.time().replace(tzinfo=None)<activity.start_time or now.time().replace(tzinfo=None)>activity.end_time: flash('Attendance is available only during the scheduled activity time.','error')
            else:
                try:
                    with db_connect() as db:
                        c=db.cursor(); c.execute('INSERT dbo.attendance(student_id,activity_id,qr_id,attendance_status,attendance_method) VALUES(?,?,?,\'PRESENT\',\'QR Code\')',session['user_id'],activity.activity_id,activity.qr_id); db.commit()
                    flash('Attendance marked PRESENT successfully.','success'); return redirect(url_for('student_dashboard'))
                except pyodbc.IntegrityError: flash('Your attendance has already been recorded for this activity.','warning')
        return render_template('scan_confirm.html',activity=activity,external=False)
    pid=session.get('external_participant_id')
    if pid and session.get('external_activity_id')==activity.activity_id:
        if request.method=='POST':
            now=datetime.now()
            if now.date()!=activity.activity_date or now.time().replace(tzinfo=None)<activity.start_time or now.time().replace(tzinfo=None)>activity.end_time: flash('Participation scan is available only during the scheduled activity time.','error')
            else:
                with db_connect() as db:
                    c=db.cursor(); c.execute("UPDATE dbo.external_participants SET participation_status='PRESENT',attendance_date=SYSDATETIME() WHERE participant_id=? AND activity_id=? AND participation_status='REGISTERED'",pid,activity.activity_id); changed=c.rowcount; db.commit()
                if changed: flash('Your participation has been recorded.','success')
                else: flash('Your participation is already recorded.','info')
                return redirect(url_for('external_registered',token=token))
        return render_template('scan_confirm.html',activity=activity,external=True)
    flash('External visitors must register for this activity before scanning attendance.','info')
    return redirect(url_for('external_register',token=token))

@app.route('/feedback/<int:activity_id>',methods=['GET','POST'])
def feedback(activity_id):
    with db_connect() as db:
        c=db.cursor(); c.execute('SELECT activity_id,activity_name,activity_date FROM dbo.activities WHERE activity_id=?',activity_id); activity=c.fetchone()
    if not activity: abort(404)
    uid=session.get('user_id') if session.get('role')=='student' else None
    pid=session.get('external_participant_id') if session.get('external_activity_id')==activity_id else None
    if not uid and not pid: flash('Please log in as a student or register as an external participant for this activity first.','warning'); return redirect(url_for('home'))
    with db_connect() as db:
        c=db.cursor()
        if uid:
            c.execute('SELECT 1 FROM dbo.attendance WHERE student_id=? AND activity_id=?',uid,activity_id)
        else:
            c.execute("SELECT 1 FROM dbo.external_participants WHERE participant_id=? AND activity_id=? AND participation_status='PRESENT'",pid,activity_id)
        eligible=bool(c.fetchone())
    if not eligible:
        flash('Feedback is available after your participation has been recorded.','warning')
        return redirect(url_for('dashboard') if uid else url_for('external_registered',token=activity_token(activity_id)))
    if request.method=='POST':
        try: rating=int(request.form.get('rating','0'))
        except ValueError: rating=0
        comments=request.form.get('comments','').strip()
        if rating not in range(1,6): flash('Choose a rating from 1 to 5.','error')
        else:
            try:
                with db_connect() as db:
                    c=db.cursor(); c.execute('INSERT dbo.feedback(activity_id,user_id,participant_id,rating,comments) VALUES(?,?,?,?,?)',activity_id,uid,pid,rating,comments); db.commit()
                flash('Thank you for your feedback.','success'); return redirect(url_for('dashboard') if uid else url_for('external_registered',token=activity_token(activity_id)))
            except pyodbc.IntegrityError: flash('Feedback has already been submitted for this activity.','warning')
    return render_template('feedback.html',activity=activity)

def activity_token(activity_id):
    with db_connect() as db:
        c=db.cursor(); c.execute('SELECT token FROM dbo.qr_tokens WHERE activity_id=?',activity_id); r=c.fetchone(); return r.token if r else ''

@app.route('/admin/external')
@role_required('admin')
def external_list():
    act=request.args.get('activity_id','')
    with db_connect() as db:
        c=db.cursor(); c.execute('SELECT activity_id,activity_name FROM dbo.activities ORDER BY activity_date DESC'); acts=c.fetchall()
        sql='''SELECT ep.participant_id,ep.participant_name,ep.organisation,ep.email,ep.contact_number,ep.participation_status,ep.created_at,ep.attendance_date,a.activity_name FROM dbo.external_participants ep LEFT JOIN dbo.activities a ON a.activity_id=ep.activity_id'''
        if act.isdigit(): sql+=' WHERE ep.activity_id=?'; c.execute(sql+' ORDER BY ep.created_at DESC',int(act))
        else: c.execute(sql+' ORDER BY ep.created_at DESC')
        rows=c.fetchall()
    return render_template('external_list.html',participants=rows,activities=acts,selected=act)

@app.route('/admin/feedback')
@role_required('admin')
def feedback_admin():
    with db_connect() as db:
        c=db.cursor(); c.execute('''SELECT f.feedback_date,a.activity_name,f.rating,f.comments,COALESCE(u.full_name,ep.participant_name) AS submitter,CASE WHEN f.user_id IS NULL THEN 'External' ELSE 'Student' END AS category FROM dbo.feedback f JOIN dbo.activities a ON a.activity_id=f.activity_id LEFT JOIN dbo.users u ON u.user_id=f.user_id LEFT JOIN dbo.external_participants ep ON ep.participant_id=f.participant_id ORDER BY f.feedback_date DESC'''); rows=c.fetchall()
    return render_template('feedback_admin.html',feedback=rows)

@app.route('/admin/reports')
@role_required('admin')
def reports():
    with db_connect() as db:
        c=db.cursor(); c.execute('''SELECT a.activity_name,u.full_name,u.email,at.attendance_status,at.attendance_method,at.attendance_date FROM dbo.attendance at JOIN dbo.users u ON u.user_id=at.student_id JOIN dbo.activities a ON a.activity_id=at.activity_id ORDER BY at.attendance_date DESC'''); student_rows=c.fetchall()
        c.execute('''SELECT a.activity_name,e.participant_name,e.organisation,e.email,e.participation_status,e.attendance_date FROM dbo.external_participants e JOIN dbo.activities a ON a.activity_id=e.activity_id ORDER BY e.created_at DESC'''); external_rows=c.fetchall()
    return render_template('reports.html',student_rows=student_rows,external_rows=external_rows)

@app.route('/admin/export')
@role_required('admin')
def export_csv():
    out=io.StringIO(); w=csv.writer(out); w.writerow(['Activity','Participant type','Name','Email','Organisation','Status','Date'])
    with db_connect() as db:
        c=db.cursor(); c.execute('''SELECT a.activity_name,'Student',u.full_name,u.email,'',at.attendance_status,at.attendance_date FROM dbo.attendance at JOIN dbo.users u ON u.user_id=at.student_id JOIN dbo.activities a ON a.activity_id=at.activity_id UNION ALL SELECT a.activity_name,'External',e.participant_name,e.email,e.organisation,e.participation_status,e.attendance_date FROM dbo.external_participants e JOIN dbo.activities a ON a.activity_id=e.activity_id ORDER BY 1,2,3''')
        for r in c.fetchall(): w.writerow(list(r))
    data=io.BytesIO(out.getvalue().encode('utf-8-sig')); data.seek(0); return send_file(data,mimetype='text/csv',as_attachment=True,download_name='CampusAttend_Participation_Report.csv')

@app.route('/activities')
def public_activities():
    with db_connect() as db:
        c=db.cursor(); c.execute('SELECT activity_id,activity_name,activity_type,activity_date,start_time,end_time,venue,description FROM dbo.activities WHERE is_active=1 ORDER BY activity_date,start_time'); rows=c.fetchall()
    return render_template('public_activities.html',activities=rows)

@app.errorhandler(400)
def bad_request(_): return render_template('error.html',code=400,message='The request could not be verified. Refresh the page and try again.'),400
@app.errorhandler(403)
def forbidden(_): return render_template('error.html',code=403,message='You do not have permission to access this page.'),403
@app.errorhandler(404)
def not_found(_): return render_template('error.html',code=404,message='The requested page was not found.'),404

if __name__=='__main__':
    init_db()
    app.run(host='0.0.0.0',port=int(os.environ.get('PORT',5000)),debug=os.environ.get('FLASK_DEBUG','0')=='1')
