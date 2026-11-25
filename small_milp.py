"""Small three-index MILP, mirroring the thesis with documented corrections."""
import time
import pulp
from routing import seconds_matrix, validate_settings, route_metrics

def solve_small(data, settings):
    # This teaching model implements the summary's duration-only version.
    if settings['enforce_store_windows']:
        raise ValueError('Small MILP is duration-only; turn off store windows for this test')
    validate_settings(settings,data)
    n=len(data['labels'])-1; trucks=range(settings['trucks']); nodes=range(n+1); stores=range(1,n+1)
    model=pulp.LpProblem('Delivery_truck_routing',pulp.LpMinimize)
    x={(i,j,k):pulp.LpVariable(f'x_{i}_{j}_{k}',cat='Binary') for k in trucks for i in nodes for j in nodes if i!=j}
    use={k:pulp.LpVariable(f'use_{k}',cat='Binary') for k in trucks}
    u={i:pulp.LpVariable(f'order_{i}',lowBound=1,upBound=n) for i in stores}
    # Objective: minimize the sum of directed distances for every truck.
    model += pulp.lpSum(data['distance'][i][j]*x[i,j,k] for i,j,k in x)
    # (1) Each store has exactly one incoming arc across the fleet.
    for j in stores:
        model += pulp.lpSum(x[i,j,k] for k in trucks for i in nodes if i!=j)==1
    # (2) A particular truck leaves each store it enters.
    for h in stores:
        for k in trucks:
            model += pulp.lpSum(x[i,h,k] for i in nodes if i!=h)==pulp.lpSum(x[h,j,k] for j in nodes if j!=h)
    # (3) and (4) An active truck leaves and returns to the depot once.
    for k in trucks:
        model += pulp.lpSum(x[0,j,k] for j in stores)==use[k]
        model += pulp.lpSum(x[i,0,k] for i in stores)==use[k]
        if settings['use_every_truck']: model += use[k]==1
    # (5) Count each store's demand, including its arc back to the depot.
    for k in trucks:
        model += pulp.lpSum(data['demand'][i]*x[i,j,k] for i in stores for j in nodes if i!=j)<=data['capacity']
    # (6) MTZ ordering blocks disconnected store-only loops.
    for k in trucks:
        for i in stores:
            for j in stores:
                if i!=j: model += u[i]-u[j]+n*x[i,j,k]<=n-1
    # (7) Limit each truck's total travel and configured service time.
    seconds=seconds_matrix(data,settings); service=__import__('math').ceil(settings['service_minutes_per_stop']*60)
    for k in trucks:
        model += pulp.lpSum((seconds[i][j]+(service if i else 0))*x[i,j,k] for i in nodes for j in nodes if i!=j)<=settings['max_shift_hours']*3600
    # (8) Arc decisions are binary, as declared above. Orders are bounded.
    start=time.monotonic(); model.solve(pulp.PULP_CBC_CMD(msg=False,timeLimit=settings['small_case_time_limit_seconds']))
    raw_status=pulp.LpStatus[model.status]; solution_status=pulp.LpSolution.get(model.sol_status,str(model.sol_status))
    # PuLP may label a time-limited CBC incumbent as optimal in model.status.
    status = 'Optimal (proven)' if model.sol_status == pulp.LpSolutionOptimal else ('Feasible (optimality not proven)' if model.sol_status == pulp.LpSolutionIntegerFeasible else raw_status)
    # Do not present fractional or absent incumbents as a valid solution.
    if model.sol_status not in (pulp.LpSolutionOptimal,pulp.LpSolutionIntegerFeasible):
        return {'status':status,'solution_status':solution_status,'runtime_seconds':time.monotonic()-start,'routes':[],'found':False}
    routes=[]
    for k in trucks:
        if pulp.value(use[k])<0.5: continue
        route=[0]; seen=set(); current=0
        while True:
            nxt=[j for j in nodes if j!=current and (pulp.value(x[current,j,k]) or 0)>0.5]
            if len(nxt)!=1: raise RuntimeError('Invalid MILP route')
            current=nxt[0]; route.append(current)
            if current==0: break
            if current in seen: raise RuntimeError('MILP contains a cycle')
            seen.add(current)
        routes.append(route)
    visited=[v for r in routes for v in r[1:-1]]
    if sorted(visited)!=list(stores) or any(route_metrics(data,settings,r)['issues'] for r in routes): raise RuntimeError('MILP failed independent validation')
    return {'status':status,'solution_status':solution_status,'runtime_seconds':time.monotonic()-start,'routes':routes,'found':True}
