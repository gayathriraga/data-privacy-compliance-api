# Data Privacy Compliance API

An original innovation by **Gayathri S**, developed as an MBA project: a rule-based Compliance-as-a-Service prototype combining CSV checks, risk scoring, audit trails and Power BI reporting. The accompanying academic report retains the project's team attribution.

## What it does

Upload a CSV for general, finance, healthcare or retail checks. The Flask API evaluates industry-specific rules, annotates records with flags, severity and descriptions, calculates a weighted risk score, and exports an audit trail.

## Files

- [Upload API](src/api.py) and [rule definitions](src/compliance_rules.py).
- [Example inputs](examples/): four original project sample files.
- [Power BI dashboard](dashboard/compliance-dashboard.pbix).
- [Project report](reports/project-report.pdf).
- [Architecture](assets/architecture.png).
- The additional app.py and pii_classifier.py files preserve earlier data-integration and PII-detection experiments. They are not the upload API's entry point.

## Run the original upload API

Use Python 3.12:

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
.venv/Scripts/python src/api.py
```

The original script writes to **C:/ComplianceDashboardData** and creates that directory on startup. Change OUTPUT_DIR in src/api.py for your environment. Its direct-script entry point starts the Flask development server with debug enabled and listens on all interfaces; for a loopback-only local demo instead run:

```powershell
New-Item -ItemType Directory -Force C:/ComplianceDashboardData
.venv/Scripts/python -m flask --app src/api.py run --host 127.0.0.1
```

In another terminal, submit a bundled example:

```powershell
curl.exe -F "file=@examples/finance_compliance_sample_large.csv" http://127.0.0.1:5000/upload/finance -o finance_compliance_flags.csv
```

Power BI Desktop is needed to open the dashboard. Its data-source paths must be configured for your output directory; automatic refresh has not been verified.

## Verified behavior

Using temporary output storage, all four 120-row examples returned HTTP 200 and generated 2,040 audit events in total. An unsupported industry returned HTTP 400. This verified the upload route, not the companion experiments or live dashboard refresh.

## Prototype limitations

This repository preserves the submitted implementation; it does not silently change its behavior:

- Some email/phone checks return regex match objects rather than booleans. Their CSV serialization may include matched contact text.
- Checks use simplified illustrative rules and current-time retention calculations. They are not a legal compliance certification.
- Uploads overwrite each industry's output file; concurrent uploads are not isolated.
- There is no authentication or production deployment configuration.
- Earlier app.py and pii_classifier.py experiments reference an obsolete local C-drive dataset layout and need separate path configuration.
- Generated audit logs and previous output CSVs are excluded.

The original source collection remains unchanged.
