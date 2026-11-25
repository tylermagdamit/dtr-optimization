# Delivery Route Planner

Web interface for the original egg/meat delivery routing model. The original routing.py, small_milp.py and Excel workbook are unchanged.

## Deploy on Streamlit Community Cloud
1. Extract the ZIP. Upload all files inside it to the root of a GitHub repository (private if the thesis data is confidential).
2. Sign in at https://share.streamlit.io/ and choose Create app, then select the repository and branch.
3. Set the main file to `app.py`. In advanced settings select Python 3.12 if available. Deploy.
4. Test Full network and Small MILP for both products before sharing the app URL. Private apps may require authorized viewer sign-in.

The hosting server installs requirements.txt; users need only a browser and internet. Free hosting has CPU/memory limits. CBC is supplied by the selected PuLP releases. If deployment fails, inspect the app logs. No API keys are needed.

## Local development (optional)
`python -m pip install -r requirements.txt`

`python -m streamlit run app.py`

Results are held in the browser session on the server until it resets; download the ZIP to retain them. Replacement workbooks must use the original workbook layout. The small MILP mode does not support receiving windows.
