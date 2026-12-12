import pandas as pd
import re

crm_data = pd.read_csv('C:/MBA_stuff/Term_4/ITB/Project/Data/simulated_crm_data.csv')
cloud_data = pd.read_csv('C:/MBA_stuff/Term_4/ITB/Project/Data/simulated_cloud_data.csv')
onprem_data = pd.read_csv('C:/MBA_stuff/Term_4/ITB/Project/Data/simulated_onprem_data.csv')

def flag_pii_row(row):
    email_pattern = r'[^@]+@[^@]+\.[^@]+'
    phone_pattern = r'\d{3}-\d{3}-\d{4}|\(\d{3}\)\s*\d{3}-\d{4}|\d{10}'
    address_pattern = r'\d{1,5}\s\w+(\s\w+){1,5}'
    
    patterns = {
        'email': email_pattern,
        'phone': phone_pattern,
        'address': address_pattern
    }
    
    for col, value in row.items():
        for key, pat in patterns.items():
            if key in col.lower():
                if isinstance(value, str) and re.search(pat, value):
                    return True
    return False

crm_data['PII_Flag'] = crm_data.apply(flag_pii_row, axis=1)
cloud_data['PII_Flag'] = cloud_data.apply(flag_pii_row, axis=1)
onprem_data['PII_Flag'] = onprem_data.apply(flag_pii_row, axis=1)

crm_data.to_csv('crm_with_pii.csv', index=False)
cloud_data.to_csv('cloud_with_pii.csv', index=False)
onprem_data.to_csv('onprem_with_pii.csv', index=False)

print(crm_data[['customer_id', 'PII_Flag']].head())
if 'record_id' in cloud_data.columns:
    print(cloud_data[['record_id', 'PII_Flag']].head())
if 'order_id' in onprem_data.columns:
    print(onprem_data[['order_id', 'PII_Flag']].head())
