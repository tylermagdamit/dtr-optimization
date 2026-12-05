"""Reusable workbook reader, route validation and full-network routing solver."""
from __future__ import annotations
import csv
import json
import math
import time
from pathlib import Path
from openpyxl import load_workbook

BASE = Path(__file__).resolve().parent

def read_settings(path=BASE / 'settings.json'):
    with open(path, encoding='utf-8') as f:
        settings = json.load(f)
    return settings

def load_data(settings):
    product = settings['product'].lower()
    if product not in ('eggs', 'meat'):
        raise ValueError('product must be eggs or meat')
    workbook_path = Path(settings['workbook'])
    if not workbook_path.is_absolute():
        workbook_path = BASE / workbook_path
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    try:
        sheet, offset, demand_sheet, demand_col, default_capacity = (
            (' Eggs Distance Matrix', 3, 'Egg Demand', 4, 1900) if product == 'eggs'
            else ('MEAT Distance Matrix', 2, 'Meat Demand', 2, 1200))
        rows = [list(r) for r in workbook[sheet].iter_rows(values_only=True)]
        headers = list(rows[1][offset:])
        while headers and headers[-1] is None:
            headers.pop()
        n = len(headers)
        if n < 2 or any(h is None for h in headers) or len(set(headers)) != n:
            raise ValueError('Matrix has missing or duplicate column names')
        if len(rows) < n + 2:
            raise ValueError('Matrix has fewer rows than columns')
        labels = [rows[i+2][offset-1] for i in range(n)]
        if labels[1:] != headers[1:]:
            raise ValueError('Matrix row and column store labels do not match in order')
        distances = []
        for i in range(n):
            row = rows[i+2][offset:offset+n]
            if len(row) != n or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0 for v in row):
                raise ValueError(f'Invalid or missing distances in matrix row {i+3}')
            if row[i] != 0:
                raise ValueError(f'Matrix diagonal must be zero at row {i+3}')
            distances.append([float(v) for v in row])
        def named_rows(name, start):
            found = {}
            for row in workbook[name].iter_rows(min_row=start, values_only=True):
                if len(row) > 1 and row[1] is not None:
                    if row[1] in found: raise ValueError(f'Duplicate location {row[1]} in {name}')
                    found[row[1]] = row
            return found
        demands = named_rows(demand_sheet, 3)
        windows = named_rows('Store Time', 4)
        # The depot names differ slightly between matrix row and column; store names must match exactly.
        quantities, time_windows = [0.0], [None]
        for label in labels[1:]:
            if label not in demands or label not in windows:
                raise ValueError(f'Missing demand or receiving hours for {label}')
            q = demands[label][demand_col]
            if not isinstance(q, (int, float)) or isinstance(q, bool) or not math.isfinite(q) or q < 0:
                raise ValueError(f'Invalid demand for {label}; check cached Excel formulas')
            a,b = windows[label][2:4]
            if not all(isinstance(x,(int,float)) and math.isfinite(x) for x in (a,b)) or not 0 <= a < b <= 24:
                raise ValueError(f'Invalid receiving window for {label}')
            quantities.append(float(q)); time_windows.append((float(a),float(b)))
        chosen = [0] + [i for i in range(1,n) if not settings['exclude_zero_demand'] or quantities[i] > 0]
        return {'product': product, 'labels': [labels[i] for i in chosen],
                'distance': [[distances[i][j] for j in chosen] for i in chosen],
                'demand': [quantities[i] for i in chosen], 'windows': [time_windows[i] for i in chosen],
                'capacity': float(settings['capacity_kg_override'] if settings['capacity_kg_override'] is not None else default_capacity),
                'excluded': [labels[i] for i in range(1,n) if i not in chosen]}
    finally:
        workbook.close()

def validate_settings(s, data):
    for name in ('trucks','solver_seconds','small_case_stores','small_case_time_limit_seconds'):
        if not isinstance(s[name], int) or isinstance(s[name],bool) or s[name] < 1:
            raise ValueError(f'{name} must be a positive whole number')
    for name in ('use_every_truck','enforce_store_windows','exclude_zero_demand'):
        if not isinstance(s[name],bool): raise ValueError(f'{name} must be true or false')
    for name in ('speed_kmh','max_shift_hours'):
        if not isinstance(s[name],(int,float)) or not math.isfinite(s[name]) or s[name] <= 0: raise ValueError(f'{name} must be positive')
    if not isinstance(s['service_minutes_per_stop'],(int,float)) or not math.isfinite(s['service_minutes_per_stop']) or s['service_minutes_per_stop'] < 0: raise ValueError('service_minutes_per_stop must be nonnegative')
    if not isinstance(s['departure_hour'],(int,float)) or not 0 <= s['departure_hour'] < 24: raise ValueError('departure_hour must be between 0 and 24')
    if not math.isfinite(data['capacity']) or data['capacity'] <= 0: raise ValueError('capacity must be positive')
    if max(data['demand']) > data['capacity']: raise ValueError('A store demand exceeds a truck capacity; deliveries cannot be split')
    if sum(data['demand']) > data['capacity'] * s['trucks'] * (s.get('max_trips', 1) if s.get('run_type') == 'small' else 1) + 1e-9: raise ValueError('Total demand exceeds available fleet capacity')
    if s['use_every_truck'] and s['trucks'] > len(data['labels'])-1: raise ValueError('Cannot use more trucks than stores')

def subset(data, count):
    return subset_stores(data, data['labels'][1:count+1])

def subset_stores(data, selected):
    """Keep depot and exactly the chosen store labels, consistently across inputs."""
    if not selected or len(set(selected)) != len(selected):
        raise ValueError('Select at least one store, without duplicates.')
    lookup = {label: i for i, label in enumerate(data['labels'])}
    if any(label not in lookup or lookup[label] == 0 for label in selected):
        raise ValueError('Selection contains an unknown store or depot.')
    ids = [0] + [lookup[label] for label in selected]
    return {**data, 'labels': [data['labels'][i] for i in ids],
            'distance': [[data['distance'][i][j] for j in ids] for i in ids],
            'demand': [data['demand'][i] for i in ids],
            'windows': [data['windows'][i] for i in ids]}

def seconds_matrix(data,s):
    # Round each arc up so integer conversion never understates the shift time.
    return [[math.ceil(d * 3600 / s['speed_kmh'] - 1e-10) for d in row] for row in data['distance']]

def window_seconds(window, departure_hour):
    a,b = window
    # A receiving window already closed at departure refers to the next day.
    day = 24 if b < departure_hour else 0
    return math.ceil((a+day)*3600), math.floor((b+day)*3600)

def route_metrics(data, s, route):
    """Evaluate node indices including depot at both ends; independent of solver."""
    if len(route)<3 or route[0]!=0 or route[-1]!=0 or 0 in route[1:-1] or any(not isinstance(i,int) or not 0<=i<len(data['labels']) for i in route):
        raise ValueError('Each nonempty route must start and end at depot 0, without depot inside')
    km = sum(data['distance'][a][b] for a,b in zip(route,route[1:]))
    travel_seconds = sum(seconds_matrix(data,s)[a][b] for a,b in zip(route,route[1:]))
    load = sum(data['demand'][i] for i in route[1:-1])
    clock = math.ceil(s['departure_hour']*3600); start = clock
    service = math.ceil(s['service_minutes_per_stop']*60)
    matrix = seconds_matrix(data,s)
    stops=[]
    for a,b in zip(route,route[1:]):
        if a != 0: clock += service
        clock += matrix[a][b]
        if b:
            early,late=window_seconds(data['windows'][b],s['departure_hour'])
            if s['enforce_store_windows']: clock=max(clock, early)
            stops.append((b,clock))
    duration=clock-start
    issues=[]
    if load > data['capacity']+1e-9: issues.append('capacity exceeded')
    if duration > math.floor(s['max_shift_hours']*3600): issues.append('shift duration exceeded')
    if s['enforce_store_windows']:
        for b,t in stops:
            if t > window_seconds(data['windows'][b],s['departure_hour'])[1]: issues.append('late at '+data['labels'][b])
    return {'km':km,'travel_hours':travel_seconds/3600,'elapsed_hours':duration/3600,'load_kg':load,'stops':stops,'issues':issues}

def solve(data, s):
    from ortools.constraint_solver import pywrapcp, routing_enums_pb2
    validate_settings(s,data)
    start=time.monotonic(); n=len(data['labels']); k=s['trucks']
    manager=pywrapcp.RoutingIndexManager(n,k,0); model=pywrapcp.RoutingModel(manager)
    distance_index=model.RegisterTransitCallback(lambda a,b: int(round(data['distance'][manager.IndexToNode(a)][manager.IndexToNode(b)]*1000)))
    model.SetArcCostEvaluatorOfAllVehicles(distance_index)
    # Scale kg to grams, rounding demands up and capacity down conservatively.
    demand_index=model.RegisterUnaryTransitCallback(lambda a: math.ceil(data['demand'][manager.IndexToNode(a)]*1000-1e-9))
    model.AddDimensionWithVehicleCapacity(demand_index,0,[math.floor(data['capacity']*1000)]*k,True,'Load')
    seconds=seconds_matrix(data,s); service=math.ceil(s['service_minutes_per_stop']*60)
    transit=model.RegisterTransitCallback(lambda a,b: seconds[manager.IndexToNode(a)][manager.IndexToNode(b)] + (service if manager.IndexToNode(a)!=0 else 0))
    shift=math.floor(s['max_shift_hours']*3600); departure=math.ceil(s['departure_hour']*3600)
    # Absolute clock seconds allow waiting at stores and routes crossing midnight.
    horizon=departure+shift
    model.AddDimension(transit, shift if s['enforce_store_windows'] else 0, horizon, False, 'Time')
    dimension=model.GetDimensionOrDie('Time')
    for vehicle in range(k):
        dimension.CumulVar(model.Start(vehicle)).SetValue(departure)
        dimension.SetSpanUpperBoundForVehicle(shift,vehicle)
    if s['enforce_store_windows']:
        for i in range(1,n):
            a,b=window_seconds(data['windows'][i],s['departure_hour'])
            if a > horizon or b < departure:
                return {'status': 'window_outside_shift', 'runtime_seconds':time.monotonic()-start, 'routes':[], 'found':False}
            dimension.CumulVar(manager.NodeToIndex(i)).SetRange(max(a,departure), min(b,horizon))
    if s['use_every_truck']:
        for vehicle in range(k): model.solver().Add(model.ActiveVehicleVar(vehicle)==1)
    params=pywrapcp.DefaultRoutingSearchParameters()
    params.first_solution_strategy=routing_enums_pb2.FirstSolutionStrategy.PATH_CHEAPEST_ARC
    params.local_search_metaheuristic=routing_enums_pb2.LocalSearchMetaheuristic.GUIDED_LOCAL_SEARCH
    params.time_limit.seconds=s['solver_seconds']
    assignment=model.SolveWithParameters(params); elapsed=time.monotonic()-start
    status=model.status()
    if assignment is None: return {'status':status,'runtime_seconds':elapsed,'routes':[], 'found':False}
    routes=[]
    for vehicle in range(k):
        idx=model.Start(vehicle); nodes=[0]
        while not model.IsEnd(idx):
            idx=assignment.Value(model.NextVar(idx)); nodes.append(manager.IndexToNode(idx))
        if len(nodes)>2: routes.append(nodes)
    visited=[i for route in routes for i in route[1:-1]]
    if sorted(visited)!=list(range(1,n)): raise RuntimeError('Solver result failed store coverage check')
    if s['use_every_truck'] and len(routes)!=k: raise RuntimeError('Solver result failed required fleet count')
    for route in routes:
        issues=route_metrics(data,s,route)['issues']
        if issues: raise RuntimeError('Solver result failed independent checks: '+', '.join(issues))
    return {'status':status,'runtime_seconds':elapsed,'routes':routes,'found':True}

def write_results(data,s,result,folder):
    folder=Path(folder); folder.mkdir(parents=True, exist_ok=True)
    with (folder/'run_settings.json').open('w',encoding='utf-8') as f: json.dump({'settings':s, 'solver_status_code':result['status'], 'runtime_seconds':result['runtime_seconds'], 'excluded_zero_demand_stores':data['excluded'], 'included_stores':data['labels'][1:], 'found':result['found'], 'solution_status':result.get('solution_status'), 'optimality_gap':result.get('optimality_gap')},f,indent=2)
    if not result['found']:
        for old in ('routes.csv','stops.csv'):
            (folder/old).unlink(missing_ok=True)
        return
    details = result.get('trip_details') or [{'truck': i, 'trip': 1, 'start_seconds': math.ceil(s['departure_hour']*3600), 'loading_seconds': 0} for i in range(1,len(result['routes'])+1)]
    with (folder/'routes.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f); writer.writerow(['Truck','Trip','Route','Distance (km)','Travel time (hours)','Elapsed including loading, waiting and service (hours)','Load (kg)'])
        for r,d in zip(result['routes'],details):
            m=route_metrics(data,s,r); writer.writerow([d['truck'],d['trip'],' -> '.join(data['labels'][i] for i in r),round(m['km'],2),round(m['travel_hours'],3),round(m['elapsed_hours']+d['loading_seconds']/3600,3),round(m['load_kg'],2)])
    with (folder/'stops.csv').open('w',newline='',encoding='utf-8-sig') as f:
        writer=csv.writer(f); writer.writerow(['Truck','Trip','Stop order','Location','Demand (kg)','Estimated service start (hour from midnight)'])
        for r,d in zip(result['routes'],details):
            offset=d['start_seconds']+d['loading_seconds']-math.ceil(s['departure_hour']*3600)
            for order,(node,clock) in enumerate(route_metrics(data,s,r)['stops'],1): writer.writerow([d['truck'],d['trip'],order,data['labels'][node],data['demand'][node],round((clock+offset)/3600,3)])

def main():
    import argparse
    parser=argparse.ArgumentParser(description='Optimize one product using settings.json')
    parser.add_argument('--settings',default=str(BASE/'settings.json'))
    args=parser.parse_args(); s=read_settings(args.settings); data=load_data(s); result=solve(data,s)
    folder=Path(s['output_folder']); folder=folder if folder.is_absolute() else BASE/folder
    write_results(data,s,result,folder)
    print(f"Product: {data['product']} | stores: {len(data['labels'])-1} | excluded: {len(data['excluded'])}")
    print(f"Solver status code: {result['status']} | run time: {result['runtime_seconds']:.2f} s")
    if result['found']:
        total=sum(route_metrics(data,s,r)['km'] for r in result['routes'])
        print(f"Solution found: {len(result['routes'])} trucks, {total:.2f} km. A global optimum is not established.")
        print(f'Results: {folder}')
    else:
        print('No solution found in this run. This alone does not prove the problem is infeasible.')
    return 0 if result['found'] else 2

if __name__=='__main__': raise SystemExit(main())
