# Save this as app.py and run: python app.py
from flask import Flask
import pandas as pd

app = Flask(__name__)

# Load data
crm_data = pd.read_csv('C:/MBA_stuff/Term_4/ITB/Project/Data/simulated_crm_data.csv')
cloud_data = pd.read_csv('C:/MBA_stuff/Term_4/ITB/Project/Data/simulated_cloud_data.csv')
onprem_data = pd.read_csv('C:/MBA_stuff/Term_4/ITB/Project/Data/simulated_onprem_data.csv')

print(crm_data.head())
print(cloud_data.head())
print(onprem_data.head())


@app.route('/api/crm')
def get_crm():
    return crm_data.to_json(orient='records')

@app.route('/api/cloud')
def get_cloud():
    return cloud_data.to_json(orient='records')

@app.route('/api/onprem')
def get_onprem():
    return onprem_data.to_json(orient='records')

if __name__ == '__main__':
    app.run(debug=True)