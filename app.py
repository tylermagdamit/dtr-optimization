from pathlib import Path
from tempfile import TemporaryDirectory
import io
import csv
import zipfile
import streamlit as st
from routing import BASE, load_data, subset, validate_settings, solve, route_metrics, write_results
from small_milp import solve_small

st.set_page_config(page_title='Delivery Route Planner', page_icon='🚚', layout='wide')
st.title('Delivery Route Planner')
st.caption('Egg and meat delivery network | Route optimization and analysis')
with st.sidebar:
    st.header('1. Delivery data')
    product = st.radio('Product', ['eggs', 'meat'], format_func=str.title)
    mode = st.radio('Run type', ['full','small'], format_func=lambda x: 'Full network' if x=='full' else 'Small MILP test')
    upload = st.file_uploader('Optional replacement workbook', type=['xlsx'])
    st.caption('The original thesis workbook is used by default.')
    count = st.number_input('Test stores', min_value=1, value=8, step=1, disabled=mode=='full')
with st.form('assumptions'):
    st.subheader('2. Optimization assumptions')
    a,b,c = st.columns(3)
    with a:
        trucks = st.number_input('Available trucks', min_value=1, value=10, step=1)
        capacity = st.text_input('Capacity per truck (kg)', placeholder='Use default capacity')
        st.caption('Default: eggs 1,900 kg; meat 1,200 kg.')
        speed = st.number_input('Average speed (km/h)', min_value=0.1, value=60.0)
    with b:
        shift = st.number_input('Maximum shift (hours)', min_value=0.1, value=8.0)
        service = st.number_input('Unloading per stop (minutes)', min_value=0.0, value=0.0)
        departure = st.number_input('Departure time (decimal hour)', min_value=0.0, max_value=23.99, value=5.0)
    with c:
        seconds = st.number_input('Search time (seconds)', min_value=1, value=20, step=1)
        every = st.checkbox('Use every available truck')
        windows = st.checkbox('Apply store receiving hours')
        skip = st.checkbox('Skip zero-demand stores', value=True)
    submitted = st.form_submit_button('Find routes', type='primary')
if submitted:
    st.session_state.pop('result', None)
    try:
        if mode=='small' and windows:
            raise ValueError('Small MILP does not support store receiving hours. Turn that option off.')
        with st.spinner('Finding routes…'), TemporaryDirectory() as tmp:
            folder = Path(tmp)
            workbook = BASE/'thesis MATRIX DATA.xlsx'
            if upload is not None:
                workbook = folder/'input.xlsx'
                workbook.write_bytes(upload.getvalue())
            s = dict(product=product, run_type=mode, workbook=str(workbook), trucks=int(trucks), use_every_truck=every, capacity_kg_override=float(capacity) if capacity.strip() else None, speed_kmh=speed, max_shift_hours=shift, service_minutes_per_stop=service, departure_hour=departure, solver_seconds=int(seconds), enforce_store_windows=windows, exclude_zero_demand=skip, small_case_stores=int(count), small_case_time_limit_seconds=int(seconds), output_folder='')
            data = load_data(s)
            if mode=='small':
                if count>len(data['labels'])-1: raise ValueError('Test stores cannot exceed included stores.')
                data = subset(data,int(count))
            validate_settings(s,data)
            result = solve_small(data,s) if mode=='small' else solve(data,s)
            s['workbook'] = upload.name if upload is not None else workbook.name
            s['output_folder'] = 'results'
            out = folder/'results'
            write_results(data,s,result,out)
            files = {p.name:p.read_bytes() for p in out.iterdir()}
            metrics = [route_metrics(data,s,r) for r in result['routes']]
            archive = io.BytesIO()
            with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
                for name,content in files.items(): z.writestr(name,content)
            st.session_state['result'] = dict(product=product,mode=mode,stores=len(data['labels'])-1,excluded=len(data['excluded']),result=result,metrics=metrics,files=files,archive=archive.getvalue())
    except Exception as exc:
        st.error(f'{type(exc).__name__}: {exc}')
st.subheader('3. Optimization results')
r = st.session_state.get('result')
if r is None:
    st.info('Select a product and check the assumptions, then choose Find routes.')
else:
    result = r['result']
    st.caption(f"Last completed run: {r['product'].title()} | {'Small MILP test' if r['mode']=='small' else 'Full network'} | {r['excluded']} zero-demand stores excluded")
    if not result['found']:
        st.warning('No solution found. Try a longer search time or review capacity, fleet size, shift and receiving hours. This search alone does not prove infeasibility.')
        st.write(f"Solver status: {result['status']}")
    else:
        st.success(str(result['status']) if r['mode']=='small' else 'Feasible route found; global optimality not established.')
        a,b,c,d = st.columns(4)
        a.metric('Stores served',r['stores']); b.metric('Trucks used',len(result['routes'])); c.metric('Total distance',f"{sum(m['km'] for m in r['metrics']):,.2f} km"); d.metric('Search time',f"{result['runtime_seconds']:.1f} s")
        for name,label in [('routes.csv','Route summary'),('stops.csv','Delivery stop sequence')]:
            st.markdown(f'**{label}**')
            st.dataframe(list(csv.DictReader(io.StringIO(r['files'][name].decode('utf-8-sig')))), hide_index=True, use_container_width=True)
    st.download_button('Download all results (ZIP)',r['archive'],file_name='route_results.zip',mime='application/zip')
    for name,content in sorted(r['files'].items()):
        st.download_button(f'Download {name}',content,file_name=name,key='download_'+name)
st.caption('Routes are estimates based on the selected assumptions. A best-found route is not necessarily the global optimum.')
