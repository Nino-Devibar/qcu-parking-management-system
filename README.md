# QCU Parking Management System (Flask + PostgreSQL)

A web-based parking management system developed for Quezon City University. It uses cameras at the Entry and Exit gates to detect and read vehicle license plates, verify registered vehicles, and record parking transactions.

Follow the steps **in order**. Every command goes in a **PowerShell terminal** opened in the project folder (in VS Code: **Terminal → New Terminal**).

---

## 1. What you need installed first (one time)

Install these programs, then restart your computer.

| **Program** | **Where to get it** | **Notes** |
|---|---|---|
| **Python 3.13** | [python.org/downloads](https://www.python.org/downloads/) | Tick **"Add python.exe to PATH"** during installation. This version is tested. |
| **PostgreSQL 16** | [postgresql.org](https://www.postgresql.org/download/windows/) | Use the default components and port **5432**. Remember the password you create for the `postgres` user. |
| **Git** | [git-scm.com](https://git-scm.com/download/win) | Keep the default installation options. |
| **VS Code** | [code.visualstudio.com](https://code.visualstudio.com/) | Optional. Install the Microsoft Python extension. |

You also need a webcam for each gate station and an internet connection for the initial setup.

Check the installations in a new PowerShell terminal. Each command should print a version number:

```powershell
python --version
git --version
```

If either command says "not recognized", check the installation and make sure Python was added to PATH.

---

## 2. Download the project and set up Python (one time)

### 2.1 Download the repository

1. Open the repository on GitHub and copy its link.
2. Open a PowerShell terminal.
3. Choose a folder for the project. Avoid OneDrive folders because syncing can interfere with Python environments.

```powershell
cd C:\Projects
```

4. Clone the repository:

```powershell
git clone <repository link>
```

5. Open the downloaded project folder:

```powershell
cd qcu-parking-management-system
```

You can also use VS Code: press `Ctrl+Shift+P`, select **Git: Clone**, paste the repository link, and open the downloaded folder.

### 2.2 Allow PowerShell to run the activation script

Run this once per Windows user. Press `Y` if asked:

```powershell
Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
```

### 2.3 Create and activate the Python environment

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\activate
```

You should now see `(.venv)` at the beginning of the terminal line.

### 2.4 Install the required packages

```powershell
pip install -r requirements.txt
```

This may take several minutes because some packages used for plate recognition are large.

---

## 3. Start PostgreSQL

PostgreSQL normally runs as a Windows service after installation.

Check its status:

```powershell
Get-Service postgresql*
```

If it is stopped, start it:

```powershell
Start-Service postgresql-x64-16
```

Starting the service may require PowerShell to be opened as Administrator. You can also start it through the Windows **Services** application.

---

## 4. Create and prepare the database (one time)

Make sure `(.venv)` is active and run:

```powershell
python manage.py init-db
```

It asks for the PostgreSQL host, port, and `postgres` password. Press Enter to use the default host `localhost` and port `5432`.

The setup creates:

- A database user named `qcu_parking`.
- The main database named `qcu_parking`.
- A separate test database named `qcu_parking_test`.
- A `.env` file containing the database connection settings and required secrets.

Next, create the database tables:

```powershell
python manage.py migrate
```

Prepare the test database:

```powershell
python manage.py migrate --test
```

Check the database connection:

```powershell
python manage.py check-db
```

Both database connections should report `OK`.

**Important:** The `.env` file contains passwords and secrets. Never upload or share it.

---

## 5. Run the system

Make sure PostgreSQL is running and the Python environment is activated.

To start the backend and both camera stations on one laptop:

```powershell
python run.py
```

Other startup options:

```powershell
python run.py --stations entry
```

Starts the backend and Entry station only.

```powershell
python run.py --stations none
```

Starts the backend without camera stations.

After starting the system, open Chrome or Edge and go to:

```text
http://127.0.0.1:5000
```

### First login

On a new and empty database, use:

- **Role:** Admin
- **Username:** Admin
- **Initial password:** password

You must change the initial password after logging in.

If you imported existing data from an older database, use the imported Admin account instead.

The system starts empty. Add people first through **People → Add person**, then register their vehicles through **Vehicles → Add vehicle**. Create Guard accounts through **Accounts**.

To stop the system, click the terminal and press `Ctrl+C`.

### Every time you want to run the system

1. Make sure PostgreSQL is running.
2. Open a terminal in the project folder.
3. Activate the Python environment:

```powershell
.venv\Scripts\activate
```

4. Start the system:

```powershell
python run.py
```

5. Open `http://127.0.0.1:5000` in your browser.

The first camera station startup downloads the EasyOCR reading model (approximately 100 MB). Later starts are faster.

---

## 6. Camera setup

The system uses two camera stations by default:

- **Entry:** Camera for incoming vehicles.
- **Exit:** Camera for outgoing vehicles.

An Admin can change the camera numbers in **Settings**.

| Camera number | Typical device |
|---|---|
| `0` | Built-in laptop camera |
| `1` | First USB webcam |
| `2` | Second USB webcam |

### Using only one camera

For testing with one camera, start the Entry station only:

```powershell
python run.py --stations entry
```

Then:

1. Log in as Admin.
2. Open **Settings**.
3. Set **Entry camera** to `0` or the camera number you want.
4. Turn **Single-Camera Mode** on.
5. Save the changes.
6. Open **Gate monitor**.

In Single-Camera Mode, the system determines the direction based on the vehicle's parking status. A vehicle already parked inside is treated as exiting; other vehicles are treated as entering.

Only one transaction can be handled at a time in this mode.

### Using two cameras

Connect both webcams and configure the **Entry camera** and **Exit camera** numbers in Settings. Turn **Single-Camera Mode** off.

Run:

```powershell
python run.py
```

The system will start both camera stations.

---

## 7. How license plate recognition works

Each camera station follows this process:

1. **Plate detection** – YOLOX-Nano detects the location of the license plate in the camera frame.
2. **Character recognition** – EasyOCR reads the characters inside the detected plate.
3. **Reading confirmation** – The system requires two consecutive agreeing reads before automatically submitting a plate.
4. **Vehicle verification** – The backend checks the plate against the registered vehicles and current parking records.
5. **Gate decision and recording** – The system processes the entry or exit and updates the parking records.

If the plate cannot be read confidently, the Gate Monitor asks the Guard to confirm or manually enter the plate number.

The manual-entry prompt can also suggest up to three similar registered or currently parked plates. These suggestions are never selected automatically; the Guard must choose the correct one.

### Plate detector

The system uses a YOLOX-Nano 640 ONNX model trained to detect rear license plates of cars and motorcycles.

- Model: `models/plate_detector_v1.onnx`
- Framework: ONNX Runtime
- Model information and limitations: `models/MODEL_CARD.md`

### OCR limitations

EasyOCR can still confuse similar characters, such as `Q` and `O`, or `Y` and `V`. Two agreeing readings help reduce errors, but they do not guarantee that every reading is correct.

Actual detection distance and real-world accuracy have not yet been established through full gate-camera testing.

---

## 8. Automated tests

The project includes automated tests for the backend, database operations, gate processing, and other system functions.

The tests use the separate `qcu_parking_test` database. They do not use the real database.

Make sure you have completed the database setup and test migration first.

Run:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests
```

The tests may take a few minutes to finish.

**Do not run the tests while another program is using the test database.**

---

## 9. Database backups

Admins can create and download database backups through:

**Settings → Database backups**

To restore a backup, stop the application first and run:

```powershell
python manage.py restore backups\your-backup-file.dump
```

Restoring replaces the current database contents. Follow the confirmation instructions before proceeding.

---

## 10. Common problems

| **Problem** | **Possible fix** |
|---|---|
| `python` is not recognized | Reinstall Python and tick "Add python.exe to PATH". |
| `running scripts is disabled on this system` | Run the PowerShell execution policy command in Step 2.2. |
| Database connection refused | Make sure the PostgreSQL service is running. |
| Password authentication failed | Check the database credentials in `.env`. |
| `SECRET_KEY is not set` | Check whether `.env` exists and contains the required settings. |
| Camera not found | Check the camera number and make sure another application is not using the webcam. |
| Backend connection lost | Check whether the backend is still running in the terminal. |

---

# IMPORTANT for the team

**Before starting work, always pull the latest changes** from GitHub:

```powershell
git pull
```

**After finishing a change, commit and push your work.**

Rules:

- **Pull first, push often.**
- Never upload `.env`, database files, backups, or captured plate images.
- Do not commit passwords, API keys, or other private information.
- Tell the team which files you are working on to avoid editing the same files at the same time.

The `.gitignore` file should exclude sensitive files and local data. Check it before committing.