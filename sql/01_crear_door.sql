/* ---------------------------------------------------------------------------
   LogSoldadura US - tablas door_ en Mantenimiento, esquema [737d]

   Idempotente: si el esquema o una tabla ya existen, no los toca.
   Lo corre una persona con permiso de crear objetos (no el adquisidor ni la web).

   Quien escribe:  el adquisidor (PC de planta)    -> door_cunas, door_puntos, door_estado
   Quien lee:      la web del servidor              -> todas (solo SELECT)
   door_recetas:   se carga a mano (02_recetas_door.sql)
   --------------------------------------------------------------------------- */
USE [Mantenimiento];
GO

IF SCHEMA_ID('737d') IS NULL
BEGIN
    EXEC('CREATE SCHEMA [737d]');
    PRINT 'Esquema [737d] creado.';
END
ELSE
    PRINT 'Esquema [737d] ya existe.';
GO

/* Una fila por cuna soldada (registro de DB_LogSold del PLC) */
IF OBJECT_ID('[737d].[door_cunas]', 'U') IS NULL
BEGIN
    CREATE TABLE [737d].[door_cunas] (
        [id]         bigint IDENTITY(1,1) NOT NULL,
        [linea]      varchar(10)  NOT NULL,          -- US1 / US2
        [nro]        int          NOT NULL,          -- nNro del PLC (contador del log)
        [fecha_plc]  datetime2(6) NOT NULL,          -- fin de soldadura, reloj del PLC (puede estar corrido)
        [fecha_real] datetime2(0) NULL,              -- fecha_plc + desfase del reloj = hora real de fin
        [leido]      datetime2(0) NOT NULL,          -- hora de la PC al leerla
        [receta]     smallint     NOT NULL,
        [total_ms]   int          NOT NULL,
        [ciclos]     smallint     NOT NULL,
        [faltantes]  smallint     NOT NULL,
        [timeouts]   smallint     NOT NULL,
        [extras]     smallint     NOT NULL,
        [pts_rec]    varchar(40)  NOT NULL,          -- json [c1..c4] puntos de la receta
        [pts_ok]     varchar(40)  NOT NULL,          -- json [c1..c4] puntos soldados
        [alta]       datetime2(0) NOT NULL CONSTRAINT [DF_door_cunas_alta] DEFAULT SYSDATETIME(),
        CONSTRAINT [PK_door_cunas] PRIMARY KEY CLUSTERED ([id]),
        -- Evita duplicados aunque escriban dos adquisidores (laptop y PC) o se reimporte
        CONSTRAINT [UQ_door_cunas] UNIQUE ([linea], [nro], [fecha_plc])
    );
    CREATE INDEX [IX_door_cunas_fecha]  ON [737d].[door_cunas] ([linea], [fecha_real]);
    CREATE INDEX [IX_door_cunas_receta] ON [737d].[door_cunas] ([linea], [receta], [fecha_real]);
    CREATE INDEX [IX_door_cunas_leido]  ON [737d].[door_cunas] ([leido]);
    PRINT 'Tabla [737d].[door_cunas] creada.';
END
ELSE
    PRINT 'Tabla [737d].[door_cunas] ya existe.';
GO

/* Tiempo de cada punto (solo puntos con tiempo > 0) */
IF OBJECT_ID('[737d].[door_puntos]', 'U') IS NULL
BEGIN
    CREATE TABLE [737d].[door_puntos] (
        [cuna_id]  bigint  NOT NULL,
        [cabezal]  tinyint NOT NULL,                 -- 1..4
        [punto]    tinyint NOT NULL,                 -- 0..14
        [ms]       int     NOT NULL,
        CONSTRAINT [PK_door_puntos] PRIMARY KEY CLUSTERED ([cuna_id], [cabezal], [punto]),
        CONSTRAINT [FK_door_puntos_cuna] FOREIGN KEY ([cuna_id])
            REFERENCES [737d].[door_cunas] ([id]) ON DELETE CASCADE
    );
    PRINT 'Tabla [737d].[door_puntos] creada.';
END
ELSE
    PRINT 'Tabla [737d].[door_puntos] ya existe.';
GO

/* Estado de cada linea segun el adquisidor (lo muestra la web) */
IF OBJECT_ID('[737d].[door_estado]', 'U') IS NULL
BEGIN
    CREATE TABLE [737d].[door_estado] (
        [linea]           varchar(10)   NOT NULL,
        [equipo]          nvarchar(60)  NULL,        -- PC que escribio (laptop / PC de planta)
        [ip]              varchar(40)   NULL,
        [db]              int           NULL,
        [conectado]       bit           NOT NULL,
        [error]           nvarchar(300) NULL,
        [total_plc]       int           NULL,        -- nTotalRegs del PLC
        [visto]           int           NULL,        -- ultimo nro leido por el adquisidor
        [perdidas]        int           NOT NULL CONSTRAINT [DF_door_estado_perdidas] DEFAULT 0,
        [inconsistencias] int           NOT NULL CONSTRAINT [DF_door_estado_incons] DEFAULT 0,
        [nuevas_sesion]   int           NOT NULL CONSTRAINT [DF_door_estado_nuevas] DEFAULT 0,
        [desfase_s]       float         NULL,        -- hora PC - hora PLC
        [ultima_lectura]  datetime2(0)  NULL,        -- reloj de la PC
        [pendientes]      int           NOT NULL CONSTRAINT [DF_door_estado_pend] DEFAULT 0,  -- cunas en el buffer sin enviar
        [actualizado]     datetime2(0)  NOT NULL,    -- reloj del SQL Server (heartbeat)
        CONSTRAINT [PK_door_estado] PRIMARY KEY CLUSTERED ([linea])
    );
    PRINT 'Tabla [737d].[door_estado] creada.';
END
ELSE
    PRINT 'Tabla [737d].[door_estado] ya existe.';
GO

/* Nombre de cada receta (solo para mostrar) */
IF OBJECT_ID('[737d].[door_recetas]', 'U') IS NULL
BEGIN
    CREATE TABLE [737d].[door_recetas] (
        [linea]   varchar(10)  NOT NULL,
        [receta]  smallint     NOT NULL,
        [nombre]  nvarchar(60) NOT NULL,
        CONSTRAINT [PK_door_recetas] PRIMARY KEY CLUSTERED ([linea], [receta])
    );
    PRINT 'Tabla [737d].[door_recetas] creada.';
END
ELSE
    PRINT 'Tabla [737d].[door_recetas] ya existe.';
GO
