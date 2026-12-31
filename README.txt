CAMPUSATTEND - COMPLETE PROJECT
================================

ABOUT
CampusAttend is a Flask + Microsoft SQL Server web portal for managing seminars,
workshops, guest lectures, NSS activities, cultural/sports events and other campus
programmes. It has two account roles: Admin and Student. External participants do
not need portal accounts.

FINAL PARTICIPATION WORKFLOWS
-----------------------------
STUDENT
1. Register once as a student.
2. Log in whenever using CampusAttend.
3. View upcoming activities.
4. Scan the activity attendance QR displayed by the organiser.
5. Confirm participation; the system records PRESENT.
6. View attendance history and submit activity feedback.

EXTERNAL PARTICIPANT / VISITOR
1. Open the activity-specific public registration link or registration QR.
2. Enter full name, organisation/institution, email and contact number.
3. Details are saved against that activity, even before feedback is submitted.
4. At the event, scan the separate activity attendance QR in the same browser.
5. Confirm participation; the external participant record changes from REGISTERED to PRESENT.
6. Submit feedback separately.

ADMIN
- Create, edit and deactivate activities of different types.
- Generate an attendance QR and a separate external registration QR.
- Regenerate the activity QR to invalidate the previous token.
- View student attendance, external participant details, scan status and feedback.
- View participation reports and export CSV.

TECHNOLOGY
Python, Flask, HTML, CSS, Microsoft SQL Server, pyodbc, qrcode and Pillow.

INSTALLATION (WINDOWS)
----------------------
1. Install Python 3.10+ (3.12/3.13 recommended), Microsoft SQL Server and SSMS.
2. Install Microsoft ODBC Driver 17 or 18 for SQL Server.
3. Extract this ZIP to a normal writable folder, e.g. C:\CampusAttend.
4. Open Command Prompt in the extracted CampusAttend_Release folder.
5. Create and activate a virtual environment:
      py -m venv .venv
      .venv\Scripts\activate
6. Install packages:
      python -m pip install -r requirements.txt
7. Ensure SQL Server is running and Windows Authentication can connect to it.
8. Edit the SQL Server name in environment settings if needed:
      set CAMPUSATTEND_SQL_SERVER=YOUR_SERVER_NAME
      set CAMPUSATTEND_DATABASE=CampusAttendanceDB
      set CAMPUSATTEND_ODBC_DRIVER=ODBC Driver 17 for SQL Server
   If you will scan QR codes from a phone on the same Wi-Fi, also set the PC's
   reachable LAN URL (replace the example IP):
      set CAMPUSATTEND_PUBLIC_URL=http://192.168.1.10:5000
   Allow port 5000 through Windows Firewall for your private network if needed.
9. Start the app:
      python app.py
10. Open http://127.0.0.1:5000

The app creates the six required tables and performs additive migrations at startup.
It does not drop tables or delete existing records. Back up your existing database
before testing any migration.

DEMO ADMIN
-----------
Email: admin@campusattend.local
Password: Admin@123
Change this demo password / remove the demo account before any real deployment.
Students create their own accounts using Student Sign Up.

QR CODE USE
-----------
- Admin creates an activity and generates its QR codes.
- Attendance QR: displayed at the event for logged-in students and registered guests.
- External registration QR: shared with visiting participants before the event.
- External registration and attendance scan should be completed in the same mobile
  browser so the registration session is available when the attendance QR opens.
- For phone scanning, the web app must be reachable from the phone. Use a trusted
  HTTPS deployment or a local network setup with an appropriate secure context.
  Camera/browser behaviour can differ on plain HTTP LAN addresses.

DATABASE ENTITIES (SIX)
-----------------------
1. USER: user_id, full_name, email, password_hash, role, registration_date.
2. ACTIVITY: activity_id, activity_name, description, activity_type, activity_date,
   start_time, end_time, venue, participation_hours, is_active, created_by, created_at.
3. QR_TOKEN: qr_id, activity_id, token, created_at.
4. ATTENDANCE: attendance_id, student_id, activity_id, qr_id, attendance_date,
   attendance_status, attendance_method. Unique student/activity pair.
5. EXTERNAL_PARTICIPANT: participant_id, activity_id, participant_name, organisation,
   email, contact_number, participation_status, attendance_date, created_at.
   Unique email per activity. This records registration and later QR participation.
6. FEEDBACK: feedback_id, activity_id, user_id, participant_id, rating, comments,
   feedback_date. Submitter is either a student user or external participant.

IMPORTANT DESIGN NOTES
---------------------
- Student registration is once only; external participant registration is activity-wise.
- External participants are not inserted into the student ATTENDANCE table.
- External participant registration is retained even if feedback is never submitted.
- External participation status is REGISTERED until a valid activity QR scan, then PRESENT.
- Attendance scans are accepted only on the scheduled activity date and between start/end.
- Duplicate student attendance and duplicate external registrations for the same activity
  are prevented by database uniqueness rules.
- A QR code can be shared. Organisers should display it at the event. QR scanning alone
  is not biometric or foolproof proof of physical presence.
- GPO entry restrictions / campus gate-entry permissions are outside the system.

TESTING BEFORE DEMONSTRATION
----------------------------
[ ] Start SQL Server and confirm the configured instance/database.
[ ] Run app.py and check that the tables are created/migrated.
[ ] Admin login works; create an activity with future date/time.
[ ] Generate and download both QR codes.
[ ] Register a student once; log in and check student dashboard.
[ ] Scan attendance QR during the activity window; verify PRESENT appears.
[ ] Scan again; verify duplicate attendance is blocked.
[ ] Open external registration QR; register a visitor.
[ ] Confirm visitor appears in Admin > External participants as REGISTERED.
[ ] Scan attendance QR in the same mobile browser during event time.
[ ] Confirm visitor status changes to PRESENT.
[ ] Submit student and external feedback; view Admin > Feedback.
[ ] Export participation CSV.

SECURITY / DEPLOYMENT
---------------------
Set CAMPUSATTEND_SECRET_KEY to a long random secret for deployment. Use HTTPS,
secure SQL credentials, backups and a non-demo admin password. The default local
connection uses Windows Authentication and is intended for a development setup.

LIMITATION OF THIS RELEASE
-------------------------
Static syntax/template checks can be performed in this package environment, but a
live SQL Server connection and full phone-camera end-to-end test must be completed
on the target Windows computer with its SQL Server and ODBC driver installed.
