/* ---------------------------------------------------------------------------
   LogSoldadura US - sets de cunas: que recetas pertenecen a cada set

   La web muestra la columna "Set" (pagina /secuencia y /informe) segun esta tabla,
   y la pagina /admin (con clave) la edita. Es la UNICA tabla que escribe la web.

   Las recetas valen para las dos lineas (US1 y US2): el numero de receta es el mismo.
   Cada receta esta en un solo set (PK = receta).

   Idempotente: crea la tabla si no existe y carga los sets iniciales SOLO si esta
   vacia. Correrlo de nuevo no pisa lo que se haya cambiado desde /admin.

   Permisos: el usuario de la web necesita SELECT, INSERT y DELETE sobre esta tabla
   (el usuario de scadaMtto ya los tiene si tiene permiso sobre el esquema [737d]).
   --------------------------------------------------------------------------- */
USE [Mantenimiento];
GO

IF OBJECT_ID('[737d].[door_set_recetas]', 'U') IS NULL
BEGIN
    CREATE TABLE [737d].[door_set_recetas] (
        [receta]   smallint     NOT NULL,
        [set_nro]  tinyint      NOT NULL,
        [usuario]  nvarchar(40) NULL,               -- quien lo guardo desde /admin
        [alta]     datetime2(0) NOT NULL CONSTRAINT [DF_door_set_recetas_alta] DEFAULT SYSDATETIME(),
        CONSTRAINT [PK_door_set_recetas] PRIMARY KEY CLUSTERED ([receta])
    );
    PRINT 'Tabla [737d].[door_set_recetas] creada.';
END
ELSE
    PRINT 'Tabla [737d].[door_set_recetas] ya existe.';
GO

-- Sets iniciales (26/12/2026). Solo si la tabla esta vacia.
IF NOT EXISTS (SELECT 1 FROM [737d].[door_set_recetas])
BEGIN
    INSERT INTO [737d].[door_set_recetas] (receta, set_nro, usuario) VALUES
        (12, 1, N'sql/05'), (20, 1, N'sql/05'), (14, 1, N'sql/05'), (22, 1, N'sql/05'),
        (17, 1, N'sql/05'), (13, 1, N'sql/05'), (21, 1, N'sql/05'), (15, 1, N'sql/05'),
        ( 7, 2, N'sql/05'), ( 5, 2, N'sql/05'), ( 1, 2, N'sql/05'), ( 4, 2, N'sql/05'),
        ( 8, 2, N'sql/05'), ( 6, 2, N'sql/05'), ( 3, 2, N'sql/05'), ( 2, 2, N'sql/05');
    PRINT 'Sets iniciales cargados.';
END
ELSE
    PRINT 'La tabla ya tiene datos: no se tocan.';
GO

SELECT set_nro, receta, usuario, alta FROM [737d].[door_set_recetas] ORDER BY set_nro, receta;
GO
