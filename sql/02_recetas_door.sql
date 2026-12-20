/* ---------------------------------------------------------------------------
   LogSoldadura US - nombres de receta (solo para mostrar en la web)
   Sacados de config.ini de la app de pruebas (Receta.db de cada US, 18/11).
   Para cambiar uno: UPDATE [737d].[door_recetas] SET nombre = N'...' WHERE linea='US1' AND receta=7;
   Idempotente: MERGE (inserta o actualiza).
   --------------------------------------------------------------------------- */
USE [Mantenimiento];
GO

MERGE [737d].[door_recetas] AS d
USING (VALUES
    ('US1', 1, N'FR-LH_MOD.3-4_CC_02'),
    ('US1', 2, N'FR LH/ MOD.3 - 737 CUNA 2'),
    ('US1', 3, N'FR-RH_MOD.3-4_CC_02'),
    ('US1', 4, N'RR-RH_MOD.3_G_02'),
    ('US1', 5, N'FR-LH_MOD.3-4_G_02'),
    ('US1', 6, N'FR-RH_MOD.3-4-G_02'),
    ('US1', 7, N'FR-LH_MOD.1_02'),
    ('US1', 8, N'M1 FR RH'),
    ('US1', 9, N'M4 FR LH P4L'),
    ('US1', 10, N'M4 FR RH'),
    ('US1', 11, N'M4 FR RH P4L'),
    ('US1', 12, N'FR LH/ MOD.1 - 737'),
    ('US1', 13, N'FR RH/ MOD.3 - 737'),
    ('US1', 14, N'FR LH/ MOD.3 C/CUERO - 737'),
    ('US1', 15, N'RR LH - 737'),
    ('US1', 17, N'FR RH/ MOD.1 - 737'),
    ('US1', 18, N'M4 FR LH'),
    ('US1', 20, N'FR LH/ MOD.3 - 737'),
    ('US1', 21, N'FR RH/ MOD3 C/CUERO - 737'),
    ('US1', 22, N'RR RH - 737'),
    ('US1', 23, N'M3 FR LH'),
    ('US2', 2, N'RR-LH_MOD.3_G_02'),
    ('US2', 3, N'FR-RH_ MOD.3-4_CC_02'),
    ('US2', 6, N'FR-RH_MOD.3-4_G_02'),
    ('US2', 8, N'FR-RH_MOD.1_02'),
    ('US2', 10, N'FR-RH MOD.3/ GRANEADO'),
    ('US2', 13, N'FR-RH_MOD.3-4_G_01'),
    ('US2', 15, N'RR-LH_MOD.3_G_01'),
    ('US2', 17, N'FR-RH_MOD.1_01'),
    ('US2', 21, N'FR-RH_ MOD.3-4_CC_01'),
    ('US2', 22, N'RR-RH_MOD.3_G_01')
) AS s (linea, receta, nombre)
ON d.linea = s.linea AND d.receta = s.receta
WHEN MATCHED AND d.nombre <> s.nombre THEN UPDATE SET nombre = s.nombre
WHEN NOT MATCHED THEN INSERT (linea, receta, nombre) VALUES (s.linea, s.receta, s.nombre);
GO

SELECT linea, receta, nombre FROM [737d].[door_recetas] ORDER BY linea, receta;
GO
