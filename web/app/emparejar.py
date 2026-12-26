"""Emparejar soldaduras del cliente (TB-L) con cunas de nuestro log (copiado de logsold.py).

No alcanza con "la mas cercana en hora": la misma receta se repite cada auto (~1,5-2 min)
y nuestra hora sale 0..2 min despues que la del cliente. Se alinean las dos listas de
recetas en orden (como un diff): pares con la misma receta y nuestra hora entre
-60 s y +240 s de la del cliente. Asi faltantes (receta 19, cortes) no corren el resto.
"""
from datetime import timedelta

DT_MIN, DT_MAX = -60, 240
# El LCS es O(n*m): para rangos largos (informe) se alinea por bloques de eventos.
BLOQUE = 150


def alinear(ev, cu):
    """LCS entre eventos del cliente y cunas. ev: [{"t", "programa"}], cu: [{"t", "receta"}].
    Devuelve ({indice_evento: indice_cuna}, cantidad de pares)."""
    n, m = len(ev), len(cu)
    ok = lambda i, j: (ev[i]["programa"] == cu[j]["receta"]
                       and DT_MIN <= (cu[j]["t"] - ev[i]["t"]).total_seconds() <= DT_MAX)
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            L[i][j] = L[i + 1][j + 1] + 1 if ok(i, j) else max(L[i + 1][j], L[i][j + 1])
    par, i, j = {}, 0, 0
    while i < n and j < m:
        if ok(i, j) and L[i][j] == L[i + 1][j + 1] + 1:
            par[i] = j
            i += 1
            j += 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return par, len(par)


def alinear_rango(ev, cu):
    """Como alinear(), para listas largas ordenadas por hora: alinea de a BLOQUE eventos
    contra las cunas de esa franja que todavia no se usaron. Devuelve {indice_evento: indice_cuna}."""
    par, usadas = {}, set()
    for a in range(0, len(ev), BLOQUE):
        bev = ev[a:a + BLOQUE]
        t0 = bev[0]["t"] + timedelta(seconds=DT_MIN)
        t1 = bev[-1]["t"] + timedelta(seconds=DT_MAX)
        idx = [j for j, c in enumerate(cu) if t0 <= c["t"] <= t1 and j not in usadas]
        if not idx:
            continue
        p, _ = alinear(bev, [cu[j] for j in idx])
        for i, k in p.items():
            par[a + i] = idx[k]
            usadas.add(idx[k])
    return par
