<script setup lang="ts">
import { computed } from 'vue'
import { biApi } from '../api'
import { INTERNO } from '../colores'
import BarraDrill from '../components/BarraDrill.vue'
import GraficoBarras from '../components/GraficoBarras.vue'
import GraficoCard from '../components/GraficoCard.vue'
import KpiCard from '../components/KpiCard.vue'
import MapaCentros from '../components/MapaCentros.vue'
import { useBi, vacia } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'
import { entero, pct, usd } from '../formato'

const { comunes, opcion, texto, poner } = useFiltros()
const nivel = computed(() => opcion('nivel', ['provincia', 'centro'] as const, 'provincia'))
const provincia = computed(() => (nivel.value === 'centro' ? texto('provincia') : undefined))

const { datos, cargando, mensajeError } = useBi(
  () => ({ ...comunes.value, nivel: nivel.value, provincia: provincia.value }),
  biApi.logistica,
)
const kpis = computed(() => datos.value?.kpis ?? [])
const series = computed(() => datos.value?.series)

const mapa = computed(() => series.value?.mapa ?? [])
const reextracciones = computed(() => series.value?.reextracciones ?? []) // de mayor a menor tasa
const inasistencias = computed(() => series.value?.inasistencias_por_centro ?? [])

const migas = computed(() => (provincia.value ? ['Todas las provincias', provincia.value] : nivel.value === 'centro' ? ['Todas las provincias', 'Todos los centros'] : ['Todas las provincias']))
const opciones = computed(() => (nivel.value === 'provincia' ? reextracciones.value.map((f) => ({ texto: f.etiqueta, valor: f.clave })) : []))
function bajar(valor: string): void {
  if (nivel.value === 'provincia') poner({ nivel: 'centro', provincia: valor })
}
function subir(): void {
  poner({ nivel: undefined, provincia: undefined })
}

const kpi = (id: string) => kpis.value.find((k) => k.id === id)
const lecturaMapa = computed(() => {
  const k = kpi('centro_mas_reextracciones')
  return typeof k?.valor === 'string' ? `${k.valor} es el Centro con más reextracciones: ${k.contexto}.` : null
})
const lecturaReextracciones = computed(() => {
  const top = reextracciones.value[0]
  return top ? `${top.etiqueta}: ${pct(top.tasa)} de reextracción (${entero(top.reextracciones)} de ${entero(top.estudios)} estudios).` : null
})
const lecturaInasistencias = computed(() => {
  const top = inasistencias.value[0]
  const perdida = kpi('perdida_inasistencias')?.valor
  return top
    ? `${top.centro} pierde el ${pct(top.tasa)} de sus turnos (${entero(top.inasistencias)} de ${entero(top.turnos)}). Perder el pago por 5 ausencias costó ${usd(typeof perdida === 'number' ? perdida : null)}.`
    : null
})
</script>

<template>
  <section class="grid gap-6" aria-labelledby="titulo-logistica">
    <div>
      <h1 id="titulo-logistica">¿Dónde se pierden muestras y turnos?</h1>
      <p class="text-muted-foreground">Reextracciones e inasistencias por Centro de Extracción.</p>
    </div>
    <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <KpiCard v-for="k in kpis" :key="k.id" :kpi="k" />
    </div>
    <div class="grid gap-4 lg:grid-cols-2">
      <GraficoCard titulo="Centros de Extracción" :lectura="lecturaMapa" :cargando="cargando" :error="mensajeError" :vacio="vacia(mapa)">
        <MapaCentros :centros="mapa" />
      </GraficoCard>
      <GraficoCard titulo="Reextracciones" :lectura="lecturaReextracciones" :cargando="cargando" :error="mensajeError" :vacio="vacia(reextracciones)">
        <BarraDrill :migas="migas" :opciones="opciones" texto-bajar="Ver los centros de:" @subir="subir" @bajar="bajar">
          <GraficoBarras
            :filas="reextracciones"
            :etiqueta="(d) => d.etiqueta"
            :series="[{ clave: 'tasa', nombre: 'Reextracción', color: INTERNO }]"
            :extras="[
              { clave: 'reextracciones', nombre: 'Reextracciones', valor: (d) => `${entero(d.reextracciones)} de ${entero(d.estudios)}` },
            ]"
            :formato="pct"
            :clicable="nivel === 'provincia'"
            :largo-etiqueta="30"
            horizontal
            @seleccionar="(d) => bajar(String(d.clave))"
          />
        </BarraDrill>
      </GraficoCard>
      <GraficoCard titulo="Inasistencias por Centro" :lectura="lecturaInasistencias" :cargando="cargando" :error="mensajeError" :vacio="vacia(inasistencias)" ancho>
        <GraficoBarras
          :filas="inasistencias"
          :etiqueta="(d) => d.centro.replace('Centro de Extracción ', '')"
          :series="[{ clave: 'tasa', nombre: 'Inasistencia', color: INTERNO }]"
          :extras="[
            { clave: 'inasistencias', nombre: 'Turnos perdidos', valor: (d) => `${entero(d.inasistencias)} de ${entero(d.turnos)}` },
          ]"
          :formato="pct"
          horizontal
        />
      </GraficoCard>
    </div>
  </section>
</template>
