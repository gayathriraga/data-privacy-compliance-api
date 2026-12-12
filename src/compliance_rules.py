import pandas as pd
import re

def is_valid_email(val):
    return isinstance(val, str) and re.match(r"[^@]+@[^@]+\.[^@]+", val)

def is_valid_phone(val):
    return isinstance(val, str) and re.match(r"\+?\d{10,15}", str(val))

def is_masked_card(val):
    val = str(val)
    return val.startswith('XXXX-') or '*' in val

def is_recent_date(val, years):
    try:
        return (pd.Timestamp.now() - pd.to_datetime(val)).days <= 365 * years
    except Exception:
        return False

def is_region(val, allowed):
    return val in allowed

def is_amount_in_range(val, low, high):
    try:
        return low <= float(val) <= high
    except Exception:
        return False

def has_min_fields(row, required_fields):
    return all(f in row and pd.notnull(row[f]) for f in required_fields)

def phone_not_in_email(row):
    return not (str(row.get('phone', '')) in str(row.get('email', '')))

compliance_rules = {
    "general": {
        "Consent Given": {
            "func": lambda row: row.get("consent_given", False) is True,
            "risk": 5,
            "severity": "Critical",
            "description": "Consent must be explicitly given for any personal data usage."
        },
        "Valid Email": {
            "func": lambda row: is_valid_email(row.get('email')),
            "risk": 3,
            "severity": "High",
            "description": "Email field must be present and valid."
        },
        "Valid Phone": {
            "func": lambda row: is_valid_phone(row.get('phone')),
            "risk": 3,
            "severity": "Medium",
            "description": "Phone must be in valid international format."
        },
        "No Data for Deleted Account": {
            "func": lambda row: not (row.get('account_status', '').lower() == 'deleted' and row.get('Any_PII', False)),
            "risk": 7,
            "severity": "Critical",
            "description": "All PII must be deleted if account is deleted (right to be forgotten)."
        },
        "Retention by Geography": {
            "func": lambda row: is_recent_date(row.get('created_at'), 5 if row.get('country') == 'USA' else 3),
            "risk": 2,
            "severity": "Medium",
            "description": "Data in the USA can be retained for 5 years; elsewhere 3 years."
        }
    },
    "finance": {
        "Masked Card Number": {
            "func": lambda row: is_masked_card(row.get('credit_card_number')),
            "risk": 10,
            "severity": "Critical",
            "description": "Credit card numbers must always be masked."
        },
        "Audit Trail Exists": {
            "func": lambda row: row.get('audit_logged', False) is True,
            "risk": 8,
            "severity": "Critical",
            "description": "Audit trail must be present for all financial records."
        },
        "AML Large Txn (Critical)": {
            "func": lambda row: float(row.get('transaction_amount', 0)) < 10000,
            "risk": 9,
            "severity": "Critical",
            "description": "Transactions >= 10,000 require additional AML checks."
        },
        "AML Suspicious Region": {
            "func": lambda row: not is_region(row.get('country', ''), ["Iran", "North Korea", "Syria", "Cuba"]),
            "risk": 7,
            "severity": "High",
            "description": "Transactions from sanctioned regions are not allowed."
        },
        "Valid Transaction Range": {
            "func": lambda row: is_amount_in_range(row.get('transaction_amount', 0), 1, 1000000),
            "risk": 2,
            "severity": "Medium",
            "description": "Transaction must be between $1 and $1,000,000."
        },
        "Min Required Fields": {
            "func": lambda row: has_min_fields(row, ['customer_id','transaction_id','transaction_amount']),
            "risk": 2,
            "severity": "Low",
            "description": "Certain fields are mandatory for financial compliance."
        }
    },
    "healthcare": {
        "PHI Not in Logs": {
            "func": lambda row: not (row.get('health_info') and row.get('data_source') == 'logs'),
            "risk": 9,
            "severity": "Critical",
            "description": "Personal health info must not be in logs."
        },
        "Patient ID Masked for Research": {
            "func": lambda row: not (row.get('research_flag') and not str(row.get('patient_id','')).startswith("ANON")),
            "risk": 5,
            "severity": "High",
            "description": "Patient IDs must be anonymized for research purposes."
        },
        "Valid Contact": {
            "func": lambda row: is_valid_phone(row.get('contact_phone')) and is_valid_email(row.get('contact_email')),
            "risk": 3,
            "severity": "Medium",
            "description": "Valid contact info is required for each patient."
        }
    },
    "retail": {
        "PCI Masked Card": {
            "func": lambda row: is_masked_card(row.get('payment_card')),
            "risk": 8,
            "severity": "Critical",
            "description": "Payment cards must always be masked."
        },
        "Recent Last Purchase": {
            "func": lambda row: is_recent_date(row.get('last_transaction_date'), 2),
            "risk": 2,
            "severity": "Medium",
            "description": "No customer data if last purchase is >2 years ago."
        },
        "No PII in Email": {
            "func": lambda row: phone_not_in_email(row),
            "risk": 1,
            "severity": "Low",
            "description": "Email field must not contain phone number for privacy."
        }
    }
}
