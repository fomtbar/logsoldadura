/* ---------------------------------------------------------------------------
   LogSoldadura US - consultas de control (solo lectura)
   --------------------------------------------------------------------------- */
USE [Mantenimiento];
GO

-- 1) Estado de cada linea segun el adquisidor. 'seg_sin_datos' > 120 = adquisidor caido o sin red
SELECT linea, equipo, conectado, error, total_plc, visto, perdidas, pendientes, desfase_s,
       ultima_lectura, actualizado,
       DATEDIFF(SECOND, actualizado, SYSDATETIME()) AS seg_sin_datos
FROM [737d].[door_estado] WITH (NOLOCK)
ORDER BY linea;

-- 2) Cunas por dia y linea (ultimos 14 dias)
SELECT CAST(COALESCE(fecha_real, leido) AS date) AS dia, linea, COUNT(*) AS cunas,
       SUM(CASE WHEN timeouts > 0 THEN 1 ELSE 0 END) AS con_timeout,
       AVG(total_ms) AS prom_total_ms
FROM [737d].[door_cunas] WITH (NOLOCK)
WHERE COALESCE(fecha_real, leido) >= DATEADD(DAY, -14, CAST(SYSDATETIME() AS date))
GROUP BY CAST(COALESCE(fecha_real, leido) AS date), linea
ORDER BY dia DESC, linea;

-- 3) Ultimas 20 cunas
SELECT TOP 20 id, linea, nro, fecha_real, leido, fecha_plc, receta, total_ms, timeouts, faltantes
FROM [737d].[door_cunas] WITH (NOLOCK)
ORDER BY id DESC;

-- 4) Huecos en la numeracion (cunas que el adquisidor no llego a leer), ultimos 7 dias
SELECT linea, nro_anterior = LAG(nro) OVER (PARTITION BY linea ORDER BY nro), nro
INTO #n
FROM [737d].[door_cunas] WITH (NOLOCK)
WHERE COALESCE(fecha_real, leido) >= DATEADD(DAY, -7, SYSDATETIME());
SELECT linea, nro_anterior, nro, nro - nro_anterior - 1 AS faltan
FROM #n WHERE nro - nro_anterior > 1 ORDER BY linea, nro;
DROP TABLE #n;

-- 5) Tamano de las tablas
SELECT t.name AS tabla, SUM(p.rows) AS filas
FROM sys.tables t JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
WHERE t.schema_id = SCHEMA_ID('737d') AND t.name LIKE 'door[_]%'
GROUP BY t.name;
GO
