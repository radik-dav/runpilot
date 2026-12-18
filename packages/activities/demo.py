"""Synthetic sessions in metres, Monday through Sunday."""
WEEKS = {
    "previous": {"run": [5000,0,8000,0,6000,0,12000], "bike": [0,18000,0,0,0,32000,0]},
    "current": {"run": [0,7000,0,10000,0,5000,14000], "bike": [20000,0,25000,0,0,0,0]},
}


def summary(sport: str):
    distances = WEEKS["current"][sport]
    total = sum(distances)
    return dict(source="demo", daily_m=distances, total_m=total,
                change_m=total - sum(WEEKS["previous"][sport]),
                sessions=sum(value > 0 for value in distances))
