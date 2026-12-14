-- ===== Dimensiones =====
CREATE TABLE dim_fecha (
  fecha_key     int PRIMARY KEY,          -- AAAAMMDD, 0 = Sin fecha
  fecha         date,
  anio          smallint,
  trimestre     smallint,
  mes_numero    smallint,
  mes_nombre    varchar(12),
  dia           smallint,
  dia_semana    varchar(10),
  es_habil      boolean
);

CREATE TABLE dim_estado (
  estado_key    smallint PRIMARY KEY,
  codigo        varchar(40) NOT NULL,
  estado        varchar(60) NOT NULL,
  etapa         varchar(30) NOT NULL,
  responsable   varchar(40) NOT NULL,
  es_externo    boolean NOT NULL,
  orden         smallint NOT NULL
);

CREATE TABLE dim_paciente (
  paciente_key        int PRIMARY KEY,
  paciente_id         int,
  codigo_paciente     varchar(12),
  codigo_familia      varchar(12),
  grupo_etario        varchar(15),
  rango_etario        varchar(10),
  tiene_familiograma  boolean,
  cant_familiares     smallint
);

CREATE TABLE dim_medico (
  medico_key    int PRIMARY KEY,
  medico_id     int,
  medico        varchar(120),
  matricula     varchar(20),
  especialidad  varchar(60)
);

CREATE TABLE dim_patologia (
  patologia_key  int PRIMARY KEY,
  patologia_id   int,
  grupo          varchar(60),
  patologia      varchar(120),
  gen_principal  varchar(20)
);

CREATE TABLE dim_obra_social (
  obra_social_key       int PRIMARY KEY,
  obra_social_id        int,
  tipo_cobertura        varchar(30),
  obra_social           varchar(120),
  nombre_corto          varchar(30)
);

CREATE TABLE dim_centro_extraccion (
  centro_key  int PRIMARY KEY,
  centro_id   int,
  provincia   varchar(60),
  centro      varchar(120),
  lat         numeric(9,6),
  lng         numeric(9,6)
);

CREATE TABLE dim_perfil_estudio (
  perfil_key     smallint PRIMARY KEY,
  tipo_estudio   varchar(30),
  prioridad      varchar(10),
  tipo_sospecha  varchar(15),
  resultado      varchar(25)
);

CREATE TABLE dim_tipo_movimiento (
  tipo_mov_key  smallint PRIMARY KEY,
  naturaleza    varchar(15),
  tipo          varchar(30),
  medio         varchar(30)
);

CREATE TABLE dim_tramo_deuda (
  tramo_key   smallint PRIMARY KEY,
  tramo       varchar(15),
  dias_desde  smallint,
  dias_hasta  smallint,
  orden       smallint
);

-- ===== Hechos =====
CREATE TABLE fact_estudio (
  codigo_estudio          varchar(20) PRIMARY KEY,
  fecha_alta_key          int      NOT NULL REFERENCES dim_fecha,
  fecha_fin_key           int      NOT NULL REFERENCES dim_fecha,
  paciente_key            int      NOT NULL REFERENCES dim_paciente,
  medico_key              int      NOT NULL REFERENCES dim_medico,
  patologia_key           int      NOT NULL REFERENCES dim_patologia,
  obra_social_key         int      NOT NULL REFERENCES dim_obra_social,
  centro_key              int      NOT NULL REFERENCES dim_centro_extraccion,
  perfil_key              smallint NOT NULL REFERENCES dim_perfil_estudio,
  estado_actual_key       smallint NOT NULL REFERENCES dim_estado,
  tramo_deuda_key         smallint NOT NULL REFERENCES dim_tramo_deuda,
  cant_estudios           smallint NOT NULL DEFAULT 1,
  en_curso                smallint, finalizado smallint, rechazado smallint,
  reautorizado_judicial   smallint, positivo smallint, tiene_vus smallint,
  reextraccion            smallint, inasistencias smallint,
  fecha_autorizacion      date, fecha_pago date, fecha_turno date,
  fecha_extraccion        date, fecha_envio_corea date, fecha_resultado date,
  dias_total              numeric(8,2), dias_internos numeric(8,2),
  dias_externos           numeric(8,2), dias_hasta_pago numeric(8,2),
  dias_hasta_extraccion   numeric(8,2), dias_secuenciacion numeric(8,2),
  dias_bioinformatica     numeric(8,2),
  monto_total             numeric(12,2), monto_cobertura_os numeric(12,2),
  monto_descuento_cupon   numeric(12,2), monto_paciente numeric(12,2),
  monto_cobrado           numeric(12,2), deuda_actual numeric(12,2),
  dias_deuda              int
);

CREATE TABLE fact_paso_estado (
  paso_id                bigserial PRIMARY KEY,
  codigo_estudio         varchar(20) NOT NULL,
  nro_paso               smallint    NOT NULL,
  estado_key             smallint    NOT NULL REFERENCES dim_estado,
  estado_siguiente_key   smallint    NOT NULL REFERENCES dim_estado,
  fecha_entrada_key      int         NOT NULL REFERENCES dim_fecha,
  fecha_salida_key       int         NOT NULL REFERENCES dim_fecha,
  paciente_key           int         NOT NULL REFERENCES dim_paciente,
  medico_key             int         NOT NULL REFERENCES dim_medico,
  patologia_key          int         NOT NULL REFERENCES dim_patologia,
  obra_social_key        int         NOT NULL REFERENCES dim_obra_social,
  centro_key             int         NOT NULL REFERENCES dim_centro_extraccion,
  perfil_key             smallint    NOT NULL REFERENCES dim_perfil_estudio,
  dias_en_estado         numeric(8,2) NOT NULL,
  cant_pasos             smallint NOT NULL DEFAULT 1,
  en_curso               smallint NOT NULL,
  estancado              smallint NOT NULL,
  es_reingreso           smallint NOT NULL,
  UNIQUE (codigo_estudio, nro_paso)
);

CREATE TABLE fact_movimiento_financiero (
  movimiento_id     bigserial PRIMARY KEY,
  codigo_estudio    varchar(20) NOT NULL,
  id_transaccion    varchar(60),
  fecha_key         int      NOT NULL REFERENCES dim_fecha,
  tipo_mov_key      smallint NOT NULL REFERENCES dim_tipo_movimiento,
  paciente_key      int      NOT NULL REFERENCES dim_paciente,
  medico_key        int      NOT NULL REFERENCES dim_medico,
  patologia_key     int      NOT NULL REFERENCES dim_patologia,
  obra_social_key   int      NOT NULL REFERENCES dim_obra_social,
  monto_usd         numeric(12,2) NOT NULL,
  cant_movimientos  smallint NOT NULL DEFAULT 1
);

-- ===== Índices =====
CREATE INDEX ix_fe_alta     ON fact_estudio (fecha_alta_key);
CREATE INDEX ix_fe_os       ON fact_estudio (obra_social_key);
CREATE INDEX ix_fe_pat      ON fact_estudio (patologia_key);
CREATE INDEX ix_fpe_estado  ON fact_paso_estado (estado_key, en_curso);
CREATE INDEX ix_fpe_entrada ON fact_paso_estado (fecha_entrada_key);
CREATE INDEX ix_fmf_fecha   ON fact_movimiento_financiero (fecha_key, tipo_mov_key);

-- Bitácora de corridas: no se borra con el resto (no está en TABLAS); la API toma el corte de la última fila.
CREATE TABLE IF NOT EXISTS etl_corrida (
  corte      timestamptz NOT NULL,
  ejecutado  timestamptz NOT NULL DEFAULT now(),
  filas      jsonb       NOT NULL
);
-- Agregadas después (la tabla no se recrea): resultado de las 11 validaciones y duración de la corrida.
ALTER TABLE etl_corrida ADD COLUMN IF NOT EXISTS validaciones jsonb;
ALTER TABLE etl_corrida ADD COLUMN IF NOT EXISTS duracion_s numeric(8,2);
