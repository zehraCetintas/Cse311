# Program Outcome Tracker

[![CI](https://github.com/zehraCetintas/Cse311/actions/workflows/ci.yml/badge.svg?branch=development)](https://github.com/zehraCetintas/Cse311/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![Django 6.1](https://img.shields.io/badge/django-6.1-green)

A web-based system to manage and maintain **Program Outcome (PO) scores** of each student, built for Acıbadem University Computer Engineering (CSE 311 Software & CSE 321 Data Systems team project, Fall 2026).

Instructors enter assessment grades. The system turns them into Learning Outcome (LO) scores and then into Program Outcome (PO) scores, using the weights defined for each course:

```
Assessments ──(weight)──> Learning Outcomes ──(weight)──> Program Outcomes
score = Σ (weight × score) ÷ Σ weights
```

## Features

Each role has its own dashboard. After logging in, every user is sent to the right one.

**Head of faculty** (`/faculty-head/`)

- Department PO achievement chart, and an accreditation warning for POs whose department average is below 50%
- Course table with search, instructor and status filters, and sorting
- Assign or unassign the instructor of each course
- Import courses from an Acıbadem Bologna (OBS) syllabus URL
- Recalculate the LO-PO weights of a course
- PO detail page showing how each course contributes to one PO (for example `/faculty-head/po/PO1/`), with a "curriculum gap" warning when no course is mapped to that PO
- Course outcome report download (Excel)

**Instructor** (`/instructor/`)

- Assessment-to-LO weight matrix: the weights of each assessment must add up to 100%
- Bulk grade upload from Excel (see [Grade files](#grade-files))
- Course outcome report download (Excel): LO/PO scores, achievement rates and at-risk students

**Student** (`/student/`)

- Dashboard with LO scores per course and a PO radar chart
- Grades page and Program Outcomes page
- Course enrollment: enroll in or drop courses (`/student/enrollment/`)

**Everyone**

- Login with a simple math question (CAPTCHA)
- Self-registration: the system gives a login number and a temporary password
- Password reset and profile pictures

**Behind the scenes**

- **11 official Program Outcomes** of the department, loaded with one command
- **PO calculation engine:** assessment → LO → PO weighted averages
- **Bologna scraper:** imports courses, learning outcomes and assessment weights from Acıbadem OBS
- **Automatic LO-PO matching** with TF-IDF text similarity
- **Program courses only:** courses whose code starts with `ACU`, `MED` or `EMED`, and the courses in the fixed `EXCLUDED_COURSE_CODES` list, are not Computer Engineering program courses. They are left out of the dashboards and of course enrollment.
- **Demo data generator** for development and demos

## Tech stack

- Python 3.13, Django 6.1
- SQLite (development)
- Bootstrap 5, Font Awesome and Chart.js (UI)
- openpyxl, requests, BeautifulSoup, scikit-learn, Pillow
- GitHub Actions CI with ruff and coverage

## Getting started

```bash
git clone https://github.com/zehraCetintas/Cse311.git
cd Cse311

python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux

pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo_data
python manage.py runserver
```

Then open http://127.0.0.1:8000/.

## Configuration

Deployment-specific settings are read from environment variables, or from a `.env` file in the project root (ignored by git). Copy `.env.example` to `.env` to start. No configuration is needed for local development.

| Variable | Default | Description |
|---|---|---|
| `DJANGO_DEBUG` | `true` | Set to `false` on any server other people can reach |
| `DJANGO_SECRET_KEY` | development-only key | **Required when `DJANGO_DEBUG=false`**; the project refuses to start without it |
| `DJANGO_ALLOWED_HOSTS` | empty | Comma-separated host names, e.g. `example.com,www.example.com` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | empty | Comma-separated origins, e.g. `https://example.com` |

## Demo data

`python manage.py seed_demo_data` creates the 11 POs, 4 courses (CSE 211, CSE 311, CSE 321, MAT 241) with learning outcomes, assessments and PO mappings, a department head, 2 instructors, 40 students and their grades.

| Role | Username | Password |
|---|---|---|
| Department head | `demo_head` | `demo12345` |
| Instructor (CSE 211, CSE 311) | `demo_instructor1` | `demo12345` |
| Instructor (CSE 321, MAT 241) | `demo_instructor2` | `demo12345` |
| Student | `900001` … `900040` | `demo12345` |

- The data is the same every time (fixed random seed). Running the command again replaces the previous demo data.
- Only demo data is touched: demo students have numbers starting with `9`, demo courses belong to the demo instructors. If a real course with the same code already exists, the command stops without changing anything.
- Options: `--students 200` (more students), `--seed 42` (different data), `--clear` (delete demo data only).

## Grade files

On the instructor dashboard, choose a course and one of its assessments, then upload an Excel (`.xlsx`) file. The first sheet needs a header row with a student column and a grade column. Headers are matched loosely: upper or lower case and Turkish letters do not matter.

| Column | Accepted headers |
|---|---|
| Student | `Student Number`, `Student ID`, `Student No`, `Öğrenci No` or `ID`; or a name column: `Full Name`, `Student Name` or `Name` |
| Grade | `Grade`, `Score`, `Not` or `Puan` |

- Grades must be numbers from 0 to 100.
- Each row must match a student enrolled in the course: by student number first, then by full name.
- Empty rows are skipped. Uploading a file again updates the grades that already exist.
- **All or nothing:** if any row has an error, no grade is saved and the page lists the errors with their row numbers.

## Useful commands

| Command | What it does |
|---|---|
| `python manage.py load_program_outcomes` | Loads the 11 official Program Outcomes |
| `python manage.py seed_demo_data` | Creates demo courses, users, students and grades |
| `python manage.py scraper_course <url> [--course-code "CSE 311"]` | Imports a course syllabus from an Acıbadem Bologna (OBS) URL |
| `python manage.py recalculate_lo_po_weights` | Recalculates LO-PO weights (TF-IDF matcher) for all courses |
| `python manage.py export_course_report "CSE 311" [--threshold 60] [--output report.xlsx]` | Exports a course outcome report as Excel (also downloadable from the instructor and head of faculty dashboards) |
| `python manage.py delete_excluded_courses [--dry-run]` | Deletes the courses in the `EXCLUDED_COURSE_CODES` list and their data; `--dry-run` only lists them |
| `python manage.py createsuperuser` | Creates an admin account. Superusers always get the head of faculty role and can also use `/admin/` |
| `python manage.py test` | Runs the test suite |

## Working on the project

We use a feature-branch workflow:

- `main`: stable code
- `development`: integration branch; features are merged here first
- `feature/<name>` or `fix/<name>`: one branch per feature or bug fix, created from `development`

```bash
git switch development
git pull
git switch -c feature/my-feature
# ... make changes, then:
git add .
git commit -m "Describe the change"
git push -u origin feature/my-feature
```

Then open a pull request into `development` on GitHub and ask a teammate to review it.

## Code quality

Every push and pull request runs the [CI workflow](.github/workflows/ci.yml). A pull request should only be merged when CI is green. CI runs:

1. **Lint** with [ruff](https://docs.astral.sh/ruff/): undefined names, unused or duplicate imports and variables (settings in `ruff.toml`)
2. **Django system check** and a check that no model change is missing a migration
3. **Tests with coverage**: the coverage table is shown on the run's summary page, and the full HTML report can be downloaded as the `coverage-html` artifact

To run the same checks locally before pushing:

```bash
pip install ruff coverage
ruff check .
coverage run manage.py test
coverage report
```

## Team

- Zehra Çetintaş ([@zehraCetintas](https://github.com/zehraCetintas))
- Uygar Keçeli ([@UygarK27](https://github.com/UygarK27))
- [@burak671](https://github.com/burak671)
- [@adaag7](https://github.com/adaag7)
