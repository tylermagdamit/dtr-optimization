"""Small multi-trip CVRP MILP, numbered to match the thesis constraints."""
import math
import time
import pulp
from routing import seconds_matrix, validate_settings, route_metrics


def solve_small(data, settings):
    if settings['enforce_store_windows']:
        raise ValueError('Small MILP is duration-only; turn off store receiving hours.')
    validate_settings(settings, data)
    n = len(data['labels']) - 1
    K, R = range(settings['trucks']), range(settings.get('max_trips', 1))
    if not 1 <= len(R) <= 3:
        raise ValueError('Maximum trips must be 1–3.')
    V, C = range(n+1), range(1,n+1)
    seconds = seconds_matrix(data, settings)
    service = math.ceil(settings['service_minutes_per_stop']*60)
    loading = math.ceil(settings.get('initial_loading_minutes',0)*60)
    reload = math.ceil(settings.get('reload_minutes',0)*60)
    if min(loading,reload)<0: raise ValueError('Loading times must be nonnegative.')
    horizon = math.floor(settings['max_shift_hours']*3600)
    model = pulp.LpProblem('Multi_trip_delivery', pulp.LpMinimize)
    # (11) Binary arc, trip and truck decisions; continuous bounded MTZ orders.
    x = {(i,j,k,r):pulp.LpVariable(f'x_{i}_{j}_{k}_{r}',cat='Binary') for k in K for r in R for i in V for j in V if i!=j}
    y = {(k,r):pulp.LpVariable(f'y_{k}_{r}',cat='Binary') for k in K for r in R}
    z = {k:pulp.LpVariable(f'z_{k}',cat='Binary') for k in K}
    u = {(i,k,r):pulp.LpVariable(f'u_{i}_{k}_{r}',lowBound=1,upBound=n) for k in K for r in R for i in C}
    # Objective: sum every traveled arc, including depot returns.
    model += pulp.lpSum(data['distance'][i][j]*v for (i,j,k,r),v in x.items())
    # (1) Each store visited exactly once across physical trucks and trips.
    for j in C:
        model += pulp.lpSum(x[i,j,k,r] for k in K for r in R for i in V if i!=j)==1
    for k in K:
        for r in R:
            # (2) Flow conservation within each truck and trip.
            for h in C:
                model += pulp.lpSum(x[i,h,k,r] for i in V if i!=h)==pulp.lpSum(x[h,j,k,r] for j in V if j!=h)
            # (3), (4) One depot departure and return for active trips.
            model += pulp.lpSum(x[0,j,k,r] for j in C)==y[k,r]
            model += pulp.lpSum(x[i,0,k,r] for i in C)==y[k,r]
            # (5) Capacity resets on each delivery trip.
            model += pulp.lpSum(data['demand'][i]*x[i,j,k,r] for i in C for j in V if i!=j)<=data['capacity']*y[k,r]
            # (6) MTZ eliminates disconnected customer cycles.
            for i in C:
                for j in C:
                    if i!=j: model += u[i,k,r]-u[j,k,r]+n*x[i,j,k,r]<=n-1
            # (8) Activate earlier trips before later trips.
            if r>0: model += y[k,r]<=y[k,r-1]
        # (7) One cumulative shift budget per physical truck.
        model += pulp.lpSum((seconds[i][j]+(service if i else 0))*x[i,j,k,r] for r in R for i in V for j in V if i!=j)+loading*z[k]+reload*pulp.lpSum(y[k,r] for r in R if r>0)<=horizon
        # (9) Truck is used exactly when its first trip is active.
        model += z[k]==y[k,0]
    # (10) Exact fleet when checked; otherwise maximum available fleet.
    if settings['use_every_truck']: model += pulp.lpSum(z.values())==len(K)
    else: model += pulp.lpSum(z.values())<=len(K)
    # Identical trucks: remove equivalent solutions that differ only by truck number.
    for k in range(1,len(K)): model += z[k]<=z[k-1]
    start=time.monotonic()
    model.solve(pulp.PULP_CBC_CMD(msg=False,timeLimit=settings['small_case_time_limit_seconds']))
    elapsed=time.monotonic()-start
    raw=pulp.LpStatus[model.status]
    sol=pulp.LpSolution.get(model.sol_status,str(model.sol_status))
    status='Optimal (proven by solver)' if model.sol_status==pulp.LpSolutionOptimal else ('Feasible (optimality not proven)' if model.sol_status==pulp.LpSolutionIntegerFeasible else raw)
    result=dict(status=status,solution_status=sol,runtime_seconds=elapsed,routes=[],trip_details=[],found=False,optimality_gap=None)
    if model.sol_status not in (pulp.LpSolutionOptimal,pulp.LpSolutionIntegerFeasible): return result
    # Extract and independently validate every active trip, plus cumulative truck time.
    routes, details = [], []
    used=0
    for k in K:
        clock=math.ceil(settings['departure_hour']*3600)
        total=0; active=0
        for r in R:
            if (pulp.value(y[k,r]) or 0)<0.5: continue
            if r!=active: raise RuntimeError('Nonconsecutive active trips')
            active+=1
            route=[0]; seen=set(); current=0
            while True:
                nxt=[j for j in V if j!=current and (pulp.value(x[current,j,k,r]) or 0)>0.5]
                if len(nxt)!=1: raise RuntimeError('Invalid MILP route')
                current=nxt[0]; route.append(current)
                if current==0: break
                if current in seen: raise RuntimeError('MILP contains a cycle')
                seen.add(current)
            m=route_metrics(data,settings,route)
            if m['issues']: raise RuntimeError('MILP trip failed validation: '+', '.join(m['issues']))
            loadtime=loading if r==0 else reload
            duration=round(m['elapsed_hours']*3600)+loadtime
            details.append(dict(truck=k+1,trip=r+1,start_seconds=clock,loading_seconds=loadtime))
            routes.append(route); clock+=duration; total+=duration
        if total>horizon: raise RuntimeError('Cumulative truck shift exceeded')
        if active: used+=1
    if sorted(i for route in routes for i in route[1:-1])!=list(C): raise RuntimeError('Store coverage failed')
    if settings['use_every_truck'] and used!=len(K): raise RuntimeError('Exact fleet count failed')
    result.update(routes=routes,trip_details=details,found=True,trucks_used=used)
    return result
