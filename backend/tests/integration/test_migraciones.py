"""La migración inicial reproduce schema.sql 1:1; la 0002 aplica sólo el cambio documentado (D1), la
0003 agrega las columnas de la solicitud de Obra Social (DECISIONES S37), la 0004 las del familiograma
(D2), la 0005 el id del retiro de FedEx (D3), la 0006 el número de familia y la mala calidad (D4), la 0007
une las ramas de Mercado Pago y development, la 0008 agrega el acceso a la historia clínica (D5), la 0009
el servicio CDSS (D6) y la 0016 el historial del Paciente y las redes de los dispositivos (D8).
Cada prueba de migración usa una base propia. Las revisiones de cada rama se prueban por separado
de la revisión que las une."""

import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from alembic import command

from tests.conftest import BACKEND, alembic_config, borrar_base, crear_base, url_libpq

SCHEMA_SQL = BACKEND.parent / "schema.sql"
SQL_0001 = BACKEND / "alembic" / "versions" / "sql" / "0001_initial.sql"


def test_sql_de_la_migracion_es_copia_exacta_de_schema_sql() -> None:
    assert SQL_0001.read_bytes() == SCHEMA_SQL.read_bytes()


def _dump(nombre_db: str) -> str:
    salida = subprocess.run(
        ["pg_dump", "--schema-only", "--no-owner", "--no-privileges", url_libpq(nombre_db)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    # Se ignoran comentarios, líneas vacías, \restrict (pg_dump ≥ 16.10), los `SET (pg_attver=N)` que
    # escriben los pg_dump nuevos (N es interno de cada base) y la tabla de Alembic.
    salida = re.sub(r"--.*\n", "", salida)
    salida = re.sub(
        r"^ALTER TABLE ONLY \S+ ALTER COLUMN \S+ SET \(pg_attver=\d+\);\n", "", salida, flags=re.M
    )
    salida = re.sub(r"^\\(un)?restrict .*$", "", salida, flags=re.M)
    salida = re.sub(r"CREATE TABLE public\.alembic_version \(.*?\);\n", "", salida, flags=re.S)
    salida = re.sub(
        r"ALTER TABLE ONLY public\.alembic_version\s+ADD CONSTRAINT .*?;\n", "", salida, flags=re.S
    )
    return "\n".join(line for line in salida.splitlines() if line.strip())


@pytest.fixture(scope="module")
def ref() -> Iterator[str]:
    ref = f"lisogen_ref_{uuid4().hex}"
    crear_base(ref)
    try:
        with psycopg.connect(url_libpq(ref), autocommit=True) as c:
            c.execute(SCHEMA_SQL.read_text(encoding="utf-8"))  # type: ignore[arg-type]
        yield ref
    finally:
        borrar_base(ref)


@pytest.fixture
def mig() -> Iterator[str]:
    mig = f"lisogen_mig_{uuid4().hex}"
    crear_base(mig)
    try:
        yield mig
    finally:
        borrar_base(mig)


@pytest.mark.skipif(shutil.which("pg_dump") is None, reason="pg_dump no está instalado")
def test_migracion_0001_reproduce_schema_sql(ref: str, mig: str) -> None:
    command.upgrade(alembic_config(mig), "0001_initial")
    assert _dump(mig) == _dump(ref)


def _scalar(nombre_db: str, sql: str) -> object:
    with psycopg.connect(url_libpq(nombre_db)) as c:
        fila = c.execute(sql).fetchone()  # type: ignore[arg-type]
        return fila[0] if fila else None


def test_migracion_0002_pago_anulable_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "head")
    assert (
        _scalar(
            mig,
            "SELECT data_type FROM information_schema.columns "
            "WHERE table_name='pago' AND column_name='anulado_at'",
        )
        == "timestamp with time zone"
    )
    indice = str(_scalar(mig, "SELECT indexdef FROM pg_indexes WHERE indexname='ux_pago_vigente'"))
    assert "WHERE (anulado_at IS NULL)" in indice
    assert _scalar(mig, "SELECT count(*) FROM pg_constraint WHERE conname='pago_presupuesto_id_key'") == 0

    command.downgrade(cfg, "0001_initial")
    assert _scalar(mig, "SELECT count(*) FROM pg_constraint WHERE conname='pago_presupuesto_id_key'") == 1
    command.downgrade(cfg, "base")
    assert _scalar(mig, "SELECT count(*) FROM pg_tables WHERE schemaname='public'") == 1  # alembic_version
    command.upgrade(cfg, "0002_pago_anulable")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0002_pago_anulable"


def test_migracion_0005_fedex_retiro_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    columna = (
        "SELECT count(*) FROM information_schema.columns "
        "WHERE table_name='lote' AND column_name='fedex_retiro_id'"
    )
    command.upgrade(cfg, "0006_familia_y_mala_calidad")
    command.downgrade(cfg, "0005_lote_fedex_retiro")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0005_lote_fedex_retiro"
    assert _scalar(mig, columna) == 1
    command.downgrade(cfg, "0004_familiograma_api")
    assert _scalar(mig, columna) == 0
    command.upgrade(cfg, "0005_lote_fedex_retiro")
    assert _scalar(mig, columna) == 1


def _columnas_os(nombre_db: str) -> object:
    return _scalar(
        nombre_db,
        "SELECT count(*) FROM information_schema.columns WHERE table_name='presupuesto' "
        "AND column_name IN ('os_solicitud_id', 'os_url_autorizar', 'os_url_rechazar')",
    )


def test_migracion_0003_solicitud_obra_social_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "0003_solicitud_obra_social")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0003_solicitud_obra_social"
    assert _columnas_os(mig) == 3
    command.downgrade(cfg, "0002_pago_anulable")
    assert _columnas_os(mig) == 0
    command.upgrade(cfg, "0003_solicitud_obra_social")
    assert _columnas_os(mig) == 3


def _columnas_familiograma(nombre_db: str) -> object:
    return _scalar(
        nombre_db,
        "SELECT count(*) FROM information_schema.columns WHERE (table_name='familiar' "
        "AND column_name IN ('apellido', 'lado')) "
        "OR (table_name='paciente' AND column_name='familiograma_advertencias')",
    )


def test_migracion_0004_familiograma_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0006_familia_y_mala_calidad")
    command.downgrade(cfg, "0004_familiograma_api")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0004_familiograma_api"
    assert _columnas_familiograma(mig) == 3
    assert _scalar(mig, "SELECT count(*) FROM pg_type WHERE typname='lado_familiar'") == 1
    command.downgrade(cfg, "0003_solicitud_obra_social")
    assert _columnas_familiograma(mig) == 0
    assert _scalar(mig, "SELECT count(*) FROM pg_type WHERE typname='lado_familiar'") == 0
    command.upgrade(cfg, "0004_familiograma_api")
    assert _columnas_familiograma(mig) == 3


def test_migracion_0006_familia_y_mala_calidad_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0005_lote_fedex_retiro")
    with psycopg.connect(url_libpq(mig), autocommit=True) as c:  # un Paciente previo a la migración
        c.execute(
            "INSERT INTO usuario (email, password_hash, rol, nombre, apellido, telefono) "
            "VALUES ('m@test.com.ar', 'x', 'MEDICO_TRATANTE', 'M', 'T', '111111')"
        )
        c.execute("INSERT INTO profesional_medico (usuario_id, matricula) SELECT id, 'MP1' FROM usuario")
        c.execute(
            "INSERT INTO paciente (dni, nombre, apellido, fecha_nacimiento, telefono, email_contacto, "
            "es_menor_al_alta, resumen_historia_clinica, medico_alta_id) "
            "SELECT '30111222', 'A', 'B', '1990-01-01', '111111', 'a@test.com.ar', false, 'r', id "
            "FROM usuario"
        )
    command.upgrade(cfg, "0006_familia_y_mala_calidad")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0006_familia_y_mala_calidad"
    assert _scalar(mig, "SELECT familia_codigo FROM paciente") == "FAM-000001"
    with psycopg.connect(url_libpq(mig), autocommit=True) as c:  # los nuevos reciben el siguiente número
        c.execute(
            "INSERT INTO paciente (dni, nombre, apellido, fecha_nacimiento, telefono, email_contacto, "
            "es_menor_al_alta, resumen_historia_clinica, medico_alta_id) "
            "SELECT '30111333', 'C', 'D', '1990-01-01', '111111', 'c@test.com.ar', false, 'r', id "
            "FROM usuario"
        )
    assert _scalar(mig, "SELECT max(familia_codigo) FROM paciente") == "FAM-000002"
    assert _scalar(mig, "SELECT 'MALA_CALIDAD' = ANY(enum_range(NULL::motivo_reextraccion)::text[])") is True

    command.downgrade(cfg, "0005_lote_fedex_retiro")
    assert (
        _scalar(mig, "SELECT count(*) FROM information_schema.columns WHERE column_name='familia_codigo'")
        == 0
    )
    assert _scalar(mig, "SELECT 'MALA_CALIDAD' = ANY(enum_range(NULL::estado_muestra)::text[])") is False
    command.upgrade(cfg, "0006_familia_y_mala_calidad")
    assert _scalar(mig, "SELECT count(familia_codigo) FROM paciente") == 2


def test_schema_tiene_todas_las_tablas_del_contrato(ref: str) -> None:
    esperadas = set(re.findall(r"CREATE TABLE (\w+)", SCHEMA_SQL.read_text(encoding="utf-8")))
    with psycopg.connect(url_libpq(ref)) as c:
        reales = {r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")}
    assert reales == esperadas
    assert len(esperadas) == 46


def test_modelos_orm_cubren_todas_las_tablas() -> None:
    from app.models import Base

    esperadas = set(re.findall(r"CREATE TABLE (\w+)", Path(SCHEMA_SQL).read_text(encoding="utf-8")))
    # Tablas que crean migraciones posteriores a schema.sql.
    de_migraciones = {
        "intento_mercadopago", "acceso_historia", "alta_patologia_apigen",
        "generacion_sin_orden", "muestra_estado_historial", "reevaluacion_vus",
        "historial_paciente",
    }
    assert set(Base.metadata.tables) == esperadas | de_migraciones


def test_migracion_0004_intento_mercadopago_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0004_intento_mercadopago")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0004_intento_mercadopago"
    indice = _scalar(mig, "SELECT to_regclass('public.ux_intento_mp_pendiente')::text")
    assert indice == "ux_intento_mp_pendiente"
    command.downgrade(cfg, "0003_solicitud_obra_social")
    assert _scalar(mig, "SELECT to_regclass('public.intento_mercadopago')::text") is None
    command.upgrade(cfg, "0004_intento_mercadopago")


def test_migracion_0005_cancelacion_mercadopago_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0005_cancelacion_mercadopago")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0005_cancelacion_mercadopago"
    tiene_columna = (
        "SELECT count(*) FROM information_schema.columns WHERE table_name='intento_mercadopago' "
        "AND column_name='cancelacion_rechazada' AND column_default='false'"
    )
    assert _scalar(mig, tiene_columna) == 1
    command.downgrade(cfg, "0004_intento_mercadopago")
    assert _scalar(mig, tiene_columna) == 0
    command.upgrade(cfg, "0005_cancelacion_mercadopago")


def test_migracion_0006_envio_mercadopago_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0006_envio_mercadopago")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0006_envio_mercadopago"
    tiene_columna = (
        "SELECT count(*) FROM information_schema.columns WHERE table_name='intento_mercadopago' "
        "AND column_name='envio_reintentar_at' AND data_type='timestamp with time zone'"
    )
    assert _scalar(mig, tiene_columna) == 1
    command.downgrade(cfg, "0005_cancelacion_mercadopago")
    assert _scalar(mig, tiene_columna) == 0
    command.upgrade(cfg, "0006_envio_mercadopago")
    assert _scalar(mig, tiene_columna) == 1


@pytest.mark.parametrize("origen", [None, "0006_envio_mercadopago", "0006_familia_y_mala_calidad"])
def test_migracion_0007_une_las_dos_ramas(mig: str, origen: str | None) -> None:
    cfg = alembic_config(mig)
    revision_union = "0007_merge_mp_development"
    if origen is not None:
        command.upgrade(cfg, origen)

    command.upgrade(cfg, revision_union)
    command.upgrade(cfg, revision_union)

    assert _scalar(mig, "SELECT array_agg(version_num) FROM alembic_version") == [revision_union]
    indice = _scalar(mig, "SELECT to_regclass('public.ux_intento_mp_pendiente')::text")
    assert indice == "ux_intento_mp_pendiente"
    assert _scalar(mig, "SELECT 'MALA_CALIDAD' = ANY(enum_range(NULL::motivo_reextraccion)::text[])") is True


def test_migracion_0008_acceso_historia_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0008_acceso_historia")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0008_acceso_historia"
    assert (
        _scalar(mig, "SELECT count(*) FROM information_schema.tables WHERE table_name='acceso_historia'") == 1
    )
    indice = str(_scalar(mig, "SELECT indexdef FROM pg_indexes WHERE indexname='ux_acceso_historia_vigente'"))
    assert "UNIQUE" in indice and "WHERE (revocado_at IS NULL)" in indice

    command.downgrade(cfg, "0007_merge_mp_development")
    assert (
        _scalar(mig, "SELECT count(*) FROM information_schema.tables WHERE table_name='acceso_historia'") == 0
    )
    command.upgrade(cfg, "0008_acceso_historia")


def test_migracion_0009_cdss_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0009_cdss_servicio_externo")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0009_cdss_servicio_externo"
    assert _scalar(mig, "SELECT 'CDSS' = ANY(enum_range(NULL::servicio_externo)::text[])") is True

    with psycopg.connect(url_libpq(mig), autocommit=True) as c:
        c.execute(
            "INSERT INTO integracion_log (servicio, operacion, ok) VALUES ('CDSS', 'diagnosticar', true)"
        )
    assert _scalar(mig, "SELECT count(*) FROM integracion_log WHERE servicio='CDSS'") == 1

    command.downgrade(cfg, "0008_acceso_historia")
    assert _scalar(mig, "SELECT 'CDSS' = ANY(enum_range(NULL::servicio_externo)::text[])") is False
    command.upgrade(cfg, "0009_cdss_servicio_externo")
    assert _scalar(mig, "SELECT 'CDSS' = ANY(enum_range(NULL::servicio_externo)::text[])") is True


def test_migracion_0010_conserva_relaciones_y_vincula_patologias_base(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0009_cdss_servicio_externo")
    with psycopg.connect(url_libpq(mig), autocommit=True) as c:
        c.execute("INSERT INTO snomed_concepto VALUES (1, 'Cardinal')")
        c.execute("INSERT INTO patologia (id, nombre, sintoma_cardinal_id) VALUES (10, 'MPS 1', 1)")
        c.execute("INSERT INTO patologia (id, nombre, sintoma_cardinal_id) VALUES (11, 'Local', 1)")
        c.execute("INSERT INTO gen (id, simbolo) VALUES (15, 'IDUA')")
        c.execute("INSERT INTO patologia_gen VALUES (10, 15)")

    command.upgrade(cfg, "0010_patologia_apigen")
    assert _scalar(mig, "SELECT apigen_codigo FROM patologia WHERE id=10") == "MPS1"
    assert _scalar(mig, "SELECT apigen_codigo IS NULL FROM patologia WHERE id=11") is True
    assert _scalar(mig, "SELECT gen_id FROM patologia_gen WHERE patologia_id=10") == 15


def test_migracion_0011_vincula_recordatorios_desde_apigen(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0010_patologia_apigen")
    command.upgrade(cfg, "0011_recordatorio_turno")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0011_recordatorio_turno"
    assert _scalar(
        mig,
        "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name='notificacion' AND column_name='turno_id'",
    ) == "YES"
    assert _scalar(
        mig, "SELECT confrelid = 'turno'::regclass FROM pg_constraint WHERE conname='fk_notificacion_turno'"
    ) is True


def test_migracion_0012_vincula_historial_y_generacion_desde_turnos(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0011_recordatorio_turno")
    command.upgrade(cfg, "0012_orden_e_historial_muestra")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0012_orden_e_historial_muestra"
    assert _scalar(
        mig, "SELECT count(*) FROM pg_constraint WHERE conrelid='muestra_estado_historial'::regclass "
        "AND contype='f' AND confrelid IN ('muestra'::regclass, 'usuario'::regclass)"
    ) == 2
    assert _scalar(mig, "SELECT count(*) FROM generacion_sin_orden") == 0


def test_migracion_0013_conserva_avisos_anteriores_sin_reenviarlos(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0012_orden_e_historial_muestra")
    with psycopg.connect(url_libpq(mig), autocommit=True) as c:
        c.execute("""
            INSERT INTO usuario (id, email, password_hash, rol, nombre, apellido, telefono)
            VALUES (1, 'demo@example.test', 'hash', 'PACIENTE', 'Demo', 'Usuario', '000')
        """)
        c.execute("""
            INSERT INTO notificacion (usuario_id, canal, asunto, cuerpo, enviada_at)
            VALUES (1, 'MAIL', 'Pendiente', 'Demo', NULL),
                   (1, 'MAIL', 'Anterior', 'Demo', now()),
                   (1, 'APP', 'Interno', 'Demo', NULL)
        """)
    command.upgrade(cfg, "0013_seguimiento_mail")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0013_seguimiento_mail"
    assert _scalar(mig, "SELECT mail_estado FROM notificacion WHERE asunto='Anterior'") == "HISTORICO"
    assert _scalar(mig, "SELECT mail_estado FROM notificacion WHERE asunto='Pendiente'") == "PENDIENTE"
    assert _scalar(
        mig, "SELECT mail_destinatario FROM notificacion WHERE asunto='Pendiente'"
    ) == "demo@example.test"
    assert _scalar(mig, "SELECT mail_estado IS NULL FROM notificacion WHERE canal='APP'") is True


def test_migracion_0014_conserva_informe_historico(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0013_seguimiento_mail")
    with psycopg.connect(url_libpq(mig), autocommit=True) as c:
        c.execute("""
            INSERT INTO usuario (id, email, password_hash, rol, nombre, apellido, telefono)
            VALUES (1, 'medico@example.test', 'hash', 'MEDICO_TRATANTE', 'Demo', 'Medico', '000'),
                   (2, 'bio@example.test', 'hash', 'BIOINFORMATICO', 'Demo', 'Bio', '000');
            INSERT INTO profesional_medico (usuario_id, matricula) VALUES (1, 'DEMO');
            INSERT INTO paciente (id, dni, nombre, apellido, fecha_nacimiento, telefono, email_contacto,
                                  es_menor_al_alta, resumen_historia_clinica, medico_alta_id)
            VALUES (1, '1000', 'Demo', 'Paciente', '2000-01-01', '000',
                    'demo@example.test', false, 'Demo', 1);
            INSERT INTO estudio (id, codigo, paciente_id, medico_tratante_id, estado, bioinformatico_id)
            VALUES (1, 'EST-DEMO', 1, 1, 'FINALIZADO', 2);
            INSERT INTO archivo (id, tipo, nombre, mime, tamano_bytes, storage_key, sha256)
            VALUES (1, 'RESULTADO_PDF', 'historico.pdf', 'application/pdf', 42,
                    'resultado/demo', repeat('0', 64));
            INSERT INTO resultado (estudio_id, tipo, pdf_id, confirmado_por)
            VALUES (1, 'POSITIVO', 1, 2);
        """)
    command.upgrade(cfg, "0014_resultado_apigen")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0014_resultado_apigen"
    assert _scalar(mig, "SELECT tipo FROM resultado") == "POSITIVO"
    assert _scalar(mig, "SELECT pdf_id FROM resultado") == 1
    assert _scalar(mig, "SELECT detalle IS NULL FROM resultado") is True
    assert _scalar(
        mig, "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_name='resultado' AND column_name='tipo'"
    ) == "YES"


def test_migracion_0015_reevaluacion_vus_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0014_resultado_apigen")
    command.upgrade(cfg, "0015_reevaluacion_vus")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0015_reevaluacion_vus"
    assert _scalar(mig, "SELECT to_regclass('public.reevaluacion_vus')::text") == "reevaluacion_vus"
    assert _scalar(mig, "SELECT count(*) FROM pg_type WHERE typname='estado_reevaluacion_vus'") == 1

    command.downgrade(cfg, "0014_resultado_apigen")
    assert _scalar(mig, "SELECT to_regclass('public.reevaluacion_vus')::text") is None
    assert _scalar(mig, "SELECT count(*) FROM pg_type WHERE typname='estado_reevaluacion_vus'") == 0

    command.upgrade(cfg, "0015_reevaluacion_vus")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0015_reevaluacion_vus"
    assert _scalar(mig, "SELECT to_regclass('public.reevaluacion_vus')::text") == "reevaluacion_vus"


def test_migracion_0016_historial_y_redes_ida_y_vuelta(mig: str) -> None:
    cfg = alembic_config(mig)
    command.upgrade(cfg, "0015_reevaluacion_vus")
    with psycopg.connect(url_libpq(mig), autocommit=True) as c:  # un dispositivo previo a la migración
        c.execute(
            "INSERT INTO usuario (email, password_hash, rol, nombre, apellido, telefono) "
            "VALUES ('u@test.com.ar', 'x', 'ADMINISTRATIVO', 'U', 'T', '111111')"
        )
        c.execute(
            "INSERT INTO dispositivo_confiable (usuario_id, huella, ultima_ip) "
            "SELECT id, 'h1', '192.168.1.77' FROM usuario"
        )
    command.upgrade(cfg, "head")
    assert _scalar(mig, "SELECT version_num FROM alembic_version") == "0016_historial_paciente_y_redes"
    assert _scalar(mig, "SELECT redes FROM dispositivo_confiable") == ["192.168.1.0/24"]
    assert _scalar(mig, "SELECT to_regclass('public.historial_paciente')::text") == "historial_paciente"

    command.downgrade(cfg, "0015_reevaluacion_vus")
    assert _scalar(mig, "SELECT to_regclass('public.historial_paciente')::text") is None
    assert (
        _scalar(
            mig,
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name='dispositivo_confiable' AND column_name='redes'",
        )
        == 0
    )
    command.upgrade(cfg, "head")
