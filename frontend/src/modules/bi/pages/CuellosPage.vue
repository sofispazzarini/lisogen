<script setup lang="ts">
import { computed } from 'vue'
import { Badge } from '@/components/ui/badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { biApi } from '../api'
import { CATEGORIAS, EXTERNO, INTERNO, claro, porResponsable } from '../colores'
import BarraDrill from '../components/BarraDrill.vue'
import GraficoBarras from '../components/GraficoBarras.vue'
import GraficoCard from '../components/GraficoCard.vue'
import GraficoSerie from '../components/GraficoSerie.vue'
import KpiCard from '../components/KpiCard.vue'
import { useBi, vacia } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'
import { conNota, dias, entero, notaParcial, periodo } from '../formato'
import type { FilaDiasEstado } from '../tipos'

const { comunes, opcion, texto, poner } = useFiltros()
const nivel = computed(() => opcion('nivel', ['etapa', 'estado'] as const, 'etapa'))
const etapa = computed(() => (nivel.value === 'estado' ? texto('etapa') : undefined))

const { datos, cargando, mensajeError } = useBi(
  () => ({ ...comunes.value, nivel: nivel.value, etapa: etapa.value }),
  biApi.cuellos,
)
const kpis = computed(() => datos.value?.kpis ?? [])
const series = computed(() => datos.value?.series)

const diasPorEstado = computed(() => series.value?.dias_por_estado ?? []) // ya viene en `orden`
const estancados = computed(() => series.value?.estancados ?? [])

/** Pivot: {mes, etapa, cantidad} → una fila por mes con una columna por etapa (en el orden de la API). */
const etapas = computed(() => [...new Set((series.value?.abiertos_por_mes ?? []).map((f) => f.etapa))])
const abiertos = computed(() => {
  const porMes = new Map<string, Record<string, number | string | boolean>>()
  for (const f of series.value?.abiertos_por_mes ?? []) {
    const fila = porMes.get(f.mes) ?? { periodo: f.mes, parcial: f.parcial }
    fila[`e${etapas.value.indexOf(f.etapa)}`] = f.cantidad
    porMes.set(f.mes, fila)
  }
  return [...porMes.values()]
})
const seriesAbiertos = computed(() =>
  etapas.value.map((e, i) => ({ clave: `e${i}`, nombre: e, color: CATEGORIAS[i % CATEGORIAS.length]! })),
)

const migas = computed(() => (nivel.value === 'estado' && etapa.value ? ['Todas las etapas', etapa.value] : ['Todas las etapas']))
const opciones = computed(() =>
  nivel.value === 'etapa' ? diasPorEstado.value.map((f) => ({ texto: f.etiqueta, valor: f.clave })) : [],
)

function bajar(valor: string): void {
  if (nivel.value === 'etapa') poner({ nivel: 'estado', etapa: valor })
}
function subir(): void {
  poner({ nivel: undefined, etapa: undefined })
}

const lecturaDias = computed(() => {
  const lento = [...diasPorEstado.value].sort((a, b) => b.p90 - a.p90)[0]
  if (!lento) return null
  const que = nivel.value === 'etapa' ? 'la etapa más lenta' : 'el estado más lento'
  return `${lento.etiqueta} es ${que} (p90 ${dias(lento.p90)}): depende ${lento.es_externo ? 'de terceros' : 'del laboratorio'}, a cargo de ${lento.responsable}.`
})
const lecturaAbiertos = computed(() => {
  const ultimo = abiertos.value.at(-1)
  if (!ultimo) return null
  const [clave] = seriesAbiertos.value.map((s) => s.clave).sort((a, b) => Number(ultimo[b] ?? 0) - Number(ultimo[a] ?? 0))
  const s = seriesAbiertos.value.find((x) => x.clave === clave)
  return conNota(
    s
      ? `Al cierre de ${periodo(String(ultimo.periodo))}, la etapa con más estudios abiertos es ${s.nombre} (${entero(Number(ultimo[s.clave]))}).`
      : null,
    notaParcial(abiertos.value as { parcial?: boolean; periodo: string }[], (f: { periodo: string }) => f.periodo, datos.value?.meta.corte),
  )
})
const alertaEstancados = computed(() => {
  const k = kpis.value.find((x) => x.id === 'estancados_hoy')
  return typeof k?.valor === 'number' && k.valor > 0
})
</script>

<template>
  <section class="grid gap-6" aria-labelledby="titulo-cuellos">
    <div>
      <h1 id="titulo-cuellos">¿Dónde se traba el proceso?</h1>
      <p class="text-muted-foreground">Días en cada etapa y estado, y los estudios que hoy llevan más de lo normal.</p>
    </div>
    <div class="grid gap-4 sm:grid-cols-3">
      <KpiCard v-for="k in kpis" :key="k.id" :kpi="k" :alerta="k.id === 'estancados_hoy' && alertaEstancados" />
    </div>
    <div class="grid gap-4 lg:grid-cols-2">
      <GraficoCard
        titulo="Días por etapa y estado (mediana y p90)"
        :lectura="lecturaDias"
        :cargando="cargando"
        :error="mensajeError"
        :vacio="vacia(diasPorEstado)"
        ancho
      >
        <BarraDrill :migas="migas" :opciones="opciones" texto-bajar="Ver los estados de:" @subir="subir" @bajar="bajar">
          <GraficoBarras
            :filas="diasPorEstado"
            :etiqueta="(d) => d.etiqueta"
            :series="[
              { clave: 'mediana', nombre: 'Mediana', color: (d) => porResponsable((d as FilaDiasEstado).es_externo) },
              { clave: 'p90', nombre: 'p90', color: (d) => claro(porResponsable((d as FilaDiasEstado).es_externo)) },
            ]"
            :extras="[
              { clave: 'responsable', nombre: 'Responsable', valor: (d) => d.responsable },
              { clave: 'n', nombre: 'Pasos cerrados', valor: (d) => entero(d.n) },
            ]"
            :leyenda="[
              { nombre: 'Interno: mediana', color: INTERNO },
              { nombre: 'Interno: p90', color: claro(INTERNO) },
              { nombre: 'Externo: mediana', color: EXTERNO },
              { nombre: 'Externo: p90', color: claro(EXTERNO) },
            ]"
            :formato="dias"
            etiqueta-clave="p90"
            :largo-etiqueta="30"
            :clicable="nivel === 'etapa'"
            horizontal
            @seleccionar="(d) => bajar(String(d.clave))"
          />
        </BarraDrill>
      </GraficoCard>
      <GraficoCard
        titulo="Estudios abiertos por etapa al cierre de cada mes"
        :lectura="lecturaAbiertos"
        :cargando="cargando"
        :error="mensajeError"
        :vacio="vacia(abiertos)"
        ancho
      >
        <GraficoSerie :filas="abiertos" :series="seriesAbiertos" :formato="entero" tipo="area" />
      </GraficoCard>
      <GraficoCard
        titulo="Estudios estancados hoy"
        lectura="Esto es lo que hay que destrabar mañana: llevan más días que el p90 de su estado."
        :cargando="cargando"
        :error="mensajeError"
        :vacio="vacia(estancados)"
        ancho
      >
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Código</TableHead>
              <TableHead>Estado</TableHead>
              <TableHead>Responsable</TableHead>
              <TableHead class="text-right">Días</TableHead>
              <TableHead>Obra Social</TableHead>
              <TableHead>Patología</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            <TableRow v-for="f in estancados" :key="f.codigo_estudio">
              <TableCell class="font-mono text-xs">{{ f.codigo_estudio }}</TableCell>
              <TableCell>{{ f.estado }}</TableCell>
              <TableCell><Badge variant="secondary">{{ f.responsable }}</Badge></TableCell>
              <TableCell class="text-alerta text-right font-semibold tabular-nums">{{ dias(f.dias) }}</TableCell>
              <TableCell :title="f.obra_social_completo">{{ f.obra_social }}</TableCell>
              <TableCell>{{ f.patologia }}</TableCell>
            </TableRow>
          </TableBody>
        </Table>
      </GraficoCard>
    </div>
  </section>
</template>
