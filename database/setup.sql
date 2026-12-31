/* CampusAttend - SQL Server database bootstrap.
   The Flask app creates and additively migrates the six tables on startup. */
IF DB_ID(N'CampusAttendanceDB') IS NULL
    CREATE DATABASE CampusAttendanceDB;
GO
USE CampusAttendanceDB;
GO
PRINT 'CampusAttendanceDB is ready. Start app.py to create/migrate the six CampusAttend entities.';
GO
