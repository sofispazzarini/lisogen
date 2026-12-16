<script setup lang="ts">
import { computed } from 'vue'
import { biApi } from '../api'
import { CATEGORIAS, INTERNO, tramo } from '../colores'
import BarraDrill from '../components/BarraDrill.vue'
import GraficoBarras from '../components/GraficoBarras.vue'
import DonaCategorias from '../components/DonaCategorias.vue'
import GraficoCard from '../components/GraficoCard.vue'
import KpiCard from '../components/KpiCard.vue'
import { useBi, vacia } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'
import { conNota, entero, notaParcial, pct, periodo, periodoCorto, usd } from '../formato'

const { comunes, opcion, numero, poner } = useFiltros()
const nivel = computed(() => opcion('nivel', ['anio', 'trimestre', 'mes'] as const, 'anio'))
const anioPadre = computed(() => (nivel.value === 'anio' ? undefined : numero('anio_padre')))
const trimestrePadre = computed(() => (nivel.value === 'mes' ? numero('trimestre_padre') : undefined))

const { datos, cargando, mensajeError } = useBi(
  () => ({ ...comunes.value, nivel: nivel.value, anio_padre: anioPadre.value, trimestre_padre: trimestrePadre.value }),
  biApi.plata,
)
const kpis = computed(() => datos.value?.kpis ?? [])
const series = computed(() => datos.value?.series)
const usdFmt = (v: number | null) => usd(v)

/** Pivot de la caja: una columna por tipo de ingreso, períodos en orden cronológico (como vienen). */
const TIPOS = ['Pago paciente', 'Cobertura OS']
const caja = computed(() => {
  const porPeriodo = new Map<string, Record<string, number | string | boolean>>()
  for (const f of series.value?.caja ?? []) {
    const fila = porPeriodo.get(f.periodo) ?? { periodo: f.periodo, parcial: f.parcial }
    const i = TIPOS.indexOf(f.tipo)
    fila[`t${i < 0 ? TIPOS.length : i}`] = f.monto
    porPeriodo.set(f.periodo, fila)
  }
  return [...porPeriodo.values()]
})
const seriesCaja = TIPOS.map((t, i) => ({ clave: `t${i}`, nombre: t, color: i === 0 ? INTERNO : CATEGORIAS[2]! }))

const migas = computed(() => {
  const m = ['Todos los años']
  if (anioPadre.value !== undefined) m.push(String(anioPadre.value))
  if (trimestrePadre.value !== undefined) m.push(`T${trimestrePadre.value}`)
  return m
})
const opciones = computed(() =>
  nivel.value === 'mes' ? [] : caja.value.map((f) => ({ texto: periodo(String(f.periodo)), valor: String(f.periodo) })),
)
function bajar(valor: string): void {
  if (nivel.value === 'anio') poner({ nivel: 'trimestre', anio_padre: valor })
  else if (nivel.value === 'trimestre') {
    const [a, t] = valor.split('-T')
    poner({ nivel: 'mes', anio_padre: a, trimestre_padre: t })
  }
}
function subir(i: number): void {
  if (i === 0) poner({ nivel: undefined, anio_padre: undefined, trimestre_padre: undefined })
  else poner({ nivel: 'trimestre', trimestre_padre: undefined })
}

/** Pivot de la deuda: una fila por Obra Social y una columna por tramo; de mayor a menor deuda. */
const tramos = computed(() => {
  const m = new Map<number, string>()
  for (const f of series.value?.deuda_por_os ?? []) m.set(f.orden_tramo, f.tramo)
  return [...m.entries()].sort((a, b) => a[0] - b[0])
})
const deuda = computed(() => {
  const porOs = new Map<string, Record<string, number | string>>()
  for (const f of series.value?.deuda_por_os ?? []) {
    const fila = porOs.get(f.obra_social) ?? { obra_social: f.obra_social, obra_social_completo: f.obra_social_completo, total: 0 }
    fila[`r${f.orden_tramo}`] = f.monto
    fila.total = Number(fila.total) + f.monto
    porOs.set(f.obra_social, fila)
  }
  return [...porOs.values()].sort((a, b) => Number(b.total) - Number(a.total))
})
const seriesDeuda = computed(() => tramos.value.map(([orden, nombre]) => ({ clave: `r${orden}`, nombre, color: tramo(orden) })))

const rechazo = computed(() => series.value?.rechazo_por_os ?? [])
const cupones = computed(() => series.value?.cupones_por_medico ?? [])

const kpi = (id: string) => kpis.value.find((k) => k.id === id)
const alertaDeuda90 = computed(() => {
  const v = kpi('deuda_90')?.valor
  return typeof v === 'number' && v > 0
})

const lecturaCaja = computed(() => {
  const que = { anio: 'por año', trimestre: 'por trimestre', mes: 'por mes' }[nivel.value]
  return conNota(
    `Ingresos ${que}: pagos de Pacientes y cobertura de Obras Sociales.${nivel.value === 'mes' ? '' : ' Tocá una barra para abrirla.'}`,
    notaParcial(caja.value as { parcial?: boolean; periodo: string }[], (f: { periodo: string }) => f.periodo, datos.value?.meta.corte),
  )
})
const lecturaDeuda = computed(() => {
  const k = kpi('deuda_90')
  const viejas = (series.value?.deuda_por_os ?? []).filter((f) => f.orden_tramo === 4).map((f) => f.obra_social)
  if (typeof k?.valor === 'number' && k.valor > 0)
    return `${usd(k.valor)} llevan más de 90 días sin cobrarse${viejas.length ? ` (${[...new Set(viejas)].join(', ')})` : ''}.`
  return 'No hay deuda de más de 90 días.'
})
const tasaRechazo = computed(() => {
  const v = kpi('tasa_rechazo')?.valor
  return typeof v === 'number' ? v : null
})
const lecturaRechazo = computed(() => {
  const top = rechazo.value[0]
  return top
    ? `${top.obra_social} rechaza el ${pct(top.tasa)} de sus estudios; ${entero(top.reautorizados)} se reautorizaron por vía judicial.`
    : null
})
const lecturaCupones = computed(() => {
  const top = cupones.value[0]
  return top ? `${top.medico} encabeza el costo: ${entero(top.cantidad)} cupones por ${usd(top.monto)}.` : null
})
</script>

<template>
  <section class="grid gap-6" aria-labelledby="titulo-plata">
    <div>
      <h1 id="titulo-plata">¿Cuánto entra y cuánto falta cobrar?</h1>
      <p class="text-muted-foreground">Caja, deuda de Pacientes por antigüedad, rechazos de Obras Sociales y costo de los cupones.</p>
    </div>
    <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <KpiCard v-for="k in kpis" :key="k.id" :kpi="k" :alerta="k.id === 'deuda_90' && alertaDeuda90" />
    </div>
    <div class="grid gap-4 lg:grid-cols-2">
      <GraficoCard titulo="Caja por período" :lectura="lecturaCaja" :cargando="cargando" :error="mensajeError" :vacio="vacia(caja)" ancho>
        <BarraDrill :migas="migas" :opciones="opciones" texto-bajar="Abrir:" @subir="subir" @bajar="bajar">
          <GraficoBarras
            :filas="caja"
            :etiqueta="(d) => periodo(String(d.periodo))"
            :etiqueta-eje="(d) => periodoCorto(String(d.periodo))"
            :series="seriesCaja"
            :formato="usdFmt"
            :clicable="nivel !== 'mes'"
            apilado
            @seleccionar="(d) => bajar(String(d.periodo))"
          />
        </BarraDrill>
      </GraficoCard>
      <GraficoCard titulo="Deuda de Pacientes por Obra Social" :lectura="lecturaDeuda" :cargando="cargando" :error="mensajeError" :vacio="vacia(deuda)">
        <GraficoBarras
          :filas="deuda"
          :etiqueta="(d) => d.obra_social_completo"
          :etiqueta-eje="(d) => d.obra_social"
          :series="seriesDeuda"
          :formato="usdFmt"
          apilado
          horizontal
        />
      </GraficoCard>
      <GraficoCard titulo="Rechazo por Obra Social" :lectura="lecturaRechazo" :cargando="cargando" :error="mensajeError" :vacio="vacia(rechazo)">
        <DonaCategorias
          v-if="rechazo.length <= 5"
          :filas="rechazo"
          :valor="(d) => d.rechazados"
          :etiqueta="(d) => d.obra_social"
          :etiqueta-completa="(d) => d.obra_social_completo"
          :principal="(d) => `${pct(d.tasa)} rechazado`"
          :detalle="(d) =>
            `${entero(d.rechazados)} de ${entero(d.estudios)} estudios` +
            (d.reautorizados ? ` · ${entero(d.reautorizados)} reautorizado${d.reautorizados === 1 ? '' : 's'}` : '')"
          :centro="{ valor: pct(tasaRechazo), rotulo: 'rechazo' }"
          unidad="rechazados"
        />
        <GraficoBarras
          v-else
          :filas="rechazo"
          :etiqueta="(d) => d.obra_social_completo"
          :etiqueta-eje="(d) => d.obra_social"
          :series="[{ clave: 'tasa', nombre: 'Rechazo', color: INTERNO }]"
          :extras="[
            { clave: 'rechazados', nombre: 'Rechazados', valor: (d) => `${entero(d.rechazados)} de ${entero(d.estudios)}` },
            { clave: 'reautorizados', nombre: 'Reautorizados', valor: (d) => entero(d.reautorizados) },
          ]"
          :formato="pct"
          horizontal
        />
      </GraficoCard>
      <GraficoCard titulo="Costo de cupones por médico (10 primeros)" :lectura="lecturaCupones" :cargando="cargando" :error="mensajeError" :vacio="vacia(cupones)" ancho>
        <GraficoBarras
          :filas="cupones"
          :etiqueta="(d) => d.medico"
          :series="[{ clave: 'monto', nombre: 'Descuento', color: INTERNO }]"
          :extras="[{ clave: 'cantidad', nombre: 'Cupones', valor: (d) => entero(d.cantidad) }]"
          :formato="usdFmt"
          horizontal
        />
      </GraficoCard>
    </div>
  </section>
</template>
