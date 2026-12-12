from flask import Flask, request, send_file, jsonify
import pandas as pd
import os
import datetime
from compliance_rules import compliance_rules  # Your advanced, modular rules!

app = Flask(__name__)

# Directory for all dashboard files
OUTPUT_DIR = r"C:\ComplianceDashboardData"

def audit_trail_log(row_id, rule, outcome, severity, description, timestamp):
    return {
        "row_id": row_id,
        "rule": rule,
        "outcome": outcome,
        "severity": severity,
        "description": description,
        "checked_at": timestamp.strftime("%Y-%m-%d %H:%M:%S")
    }

@app.route('/upload/<industry>', methods=['POST'])
def upload(industry):
    if industry not in compliance_rules:
        return jsonify({"error": f"Industry '{industry}' not supported"}), 400

    file = request.files['file']
    df = pd.read_csv(file)
    now = pd.Timestamp.now()

    # Add Any_PII if not present, for general
    if industry == "general" and "Any_PII" not in df.columns:
        pii_cols = [col for col in df.columns if "email" in col or "phone" in col or "address" in col]
        df['Any_PII'] = df[pii_cols].notnull().any(axis=1) if pii_cols else False

    rules = compliance_rules[industry]
    audit_trails = []
    risk_scores = []
    for idx, row in df.iterrows():
        record_risk = 0
        for rule_name, rule_obj in rules.items():
            try:
                result = rule_obj["func"](row)
            except Exception:
                result = False  # Flag as failed if any error
            flag_col = f"{rule_name}_Flag"
            df.at[idx, flag_col] = result
            # Add severity and description columns
            df.at[idx, f"{rule_name}_Severity"] = rule_obj.get("severity", "")
            df.at[idx, f"{rule_name}_Desc"] = rule_obj.get("description", "")
            audit_trails.append(
                audit_trail_log(idx, rule_name, "PASS" if result else "FAIL", rule_obj.get("severity", ""), rule_obj.get("description", ""), now)
            )
            if not result:
                record_risk += rule_obj["risk"]
        risk_scores.append(record_risk)

    df["Compliance_Risk_Score"] = risk_scores

    # === Always overwrite output file for each industry ===
    output_path = os.path.join(OUTPUT_DIR, f"{industry}_compliance_flags.csv")
    df.to_csv(output_path, index=False)

    # Save audit trail for traceability (optional; can comment out)
    audit_df = pd.DataFrame(audit_trails)
    audit_df.to_csv(os.path.join(OUTPUT_DIR, f"{industry}_audit_trail_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"), index=False)

    # Response: the file is now updated for dashboard consumption
    response = send_file(
        output_path,
        mimetype='text/csv',
        as_attachment=True,
        download_name=f"{industry}_compliance_flags.csv"
    )
    return response

@app.route('/')
def home():
    return '''<h1>Compliance as a Service API</h1>
              <p>POST your CSV to /upload/&lt;industry&gt; with key "file"</p>
              <p>Supported industries: general, finance, healthcare, retail</p>'''

if __name__ == '__main__':
    # Ensure output directory exists
    if not os.path.exists(OUTPUT_DIR):
        os.makedirs(OUTPUT_DIR)
    app.run(debug=True, host='0.0.0.0')  # Use 0.0.0.0 to allow LAN/WAN access if needed
