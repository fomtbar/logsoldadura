/* ---------------------------------------------------------------------------
   LogSoldadura US - permisos SUGERIDOS (revisar con sistemas antes de correr)

   Dos roles, con permiso solo sobre las tablas door_ (no sobre todo el esquema):
     door_escritor  -> el adquisidor: lee y escribe cunas, puntos y estado
     door_lector    -> la web: solo SELECT

   Al final, descomentar y poner los usuarios reales. Si se usa el mismo usuario
   que scadaMtto para todo, alcanza con agregarlo a door_escritor (la web igual
   no escribe nada: solo hace SELECT).
   --------------------------------------------------------------------------- */
USE [Mantenimiento];
GO

IF DATABASE_PRINCIPAL_ID('door_escritor') IS NULL CREATE ROLE [door_escritor];
IF DATABASE_PRINCIPAL_ID('door_lector') IS NULL CREATE ROLE [door_lector];
GO

GRANT SELECT, INSERT, UPDATE ON [737d].[door_cunas]  TO [door_escritor];
GRANT SELECT, INSERT         ON [737d].[door_puntos] TO [door_escritor];
GRANT SELECT, INSERT, UPDATE ON [737d].[door_estado] TO [door_escritor];
GRANT SELECT                 ON [737d].[door_recetas] TO [door_escritor];

GRANT SELECT ON [737d].[door_cunas]   TO [door_lector];
GRANT SELECT ON [737d].[door_puntos]  TO [door_lector];
GRANT SELECT ON [737d].[door_estado]  TO [door_lector];
GRANT SELECT ON [737d].[door_recetas] TO [door_lector];
GO

-- Usuarios (descomentar y completar):
-- ALTER ROLE [door_escritor] ADD MEMBER [usuario_adquisidor];
-- ALTER ROLE [door_lector]   ADD MEMBER [usuario_web];
GO
