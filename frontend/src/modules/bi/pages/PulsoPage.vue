<script setup lang="ts">
import { computed } from 'vue'
import { biApi } from '../api'
import { CATEGORIAS, EXTERNO, INTERNO } from '../colores'
import GraficoBarras from '../components/GraficoBarras.vue'
import GraficoCard from '../components/GraficoCard.vue'
import GraficoSerie from '../components/GraficoSerie.vue'
import KpiCard from '../components/KpiCard.vue'
import { useBi, vacia } from '../composables/useBi'
import { useFiltros } from '../composables/useFiltros'
import { conNota, dias, entero, notaParcial, pct, periodo, periodoCorto, usd } from '../formato'

const { comunes } = useFiltros()
const { datos, cargando, mensajeError } = useBi(() => ({ ...comunes.value }), biApi.pulso)

const kpis = computed(() => datos.value?.kpis ?? [])
const series = computed(() => datos.value?.series)
const kpi = (id: string) => kpis.value.find((k) => k.id === id)

const NOTAS: Record<string, string> = {
  pct_externo: 'del tiempo de un estudio no depende del laboratorio',
}

const ingresos = computed(() => (series.value?.ingresos_finalizados ?? []).map((f) => ({ periodo: f.mes, ...f })))
const internoExterno = computed(() => series.value?.interno_externo ?? [])
const caja = computed(() => series.value?.caja_mensual ?? [])

const corte = computed(() => datos.value?.meta.corte)
const lecturaIngresos = computed(() => {
  const ultimo = ingresos.value.at(-1)
  return conNota(
    ultimo
      ? `En ${periodo(ultimo.mes)} ingresaron ${entero(ultimo.ingresados)} estudios y finalizaron ${entero(ultimo.finalizados)}.`
      : null,
    notaParcial(ingresos.value, (f: { mes: string }) => f.mes, corte.value),
  )
})
const lecturaInternoExterno = computed(() => {
  const k = kpi('pct_externo')
  return typeof k?.valor === 'number'
    ? `El ${pct(k.valor)} del tiempo de los estudios finalizados está en manos de terceros: Paciente, Obra Social, Corea y FedEx.`
    : null
})
const lecturaCaja = computed(() => {
  const mejor = [...caja.value].sort((a, b) => b.caja - a.caja)[0]
  return conNota(
    mejor ? `El mejor mes fue ${periodo(mejor.mes)}, con ${usd(mejor.caja)} de ingresos.` : null,
    notaParcial(caja.value, (f: { mes: string }) => f.mes, corte.value),
  )
})
</script>

<template>
  <section class="grid gap-6" aria-labelledby="titulo-pulso">
    <div>
      <h1 id="titulo-pulso">¿Cómo estamos hoy?</h1>
      <p class="text-muted-foreground">Volumen, demora total y cuánto del tiempo depende de terceros.</p>
    </div>
    <div class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <KpiCard v-for="k in kpis" :key="k.id" :kpi="k" :nota="NOTAS[k.id] ? `${k.contexto ?? ''} · ${NOTAS[k.id]}` : null" />
    </div>
    <p v-if="mensajeError" class="text-muted-foreground" role="alert">{{ mensajeError }}</p>
    <div class="grid gap-4 lg:grid-cols-2">
      <GraficoCard
        titulo="Ingresados vs finalizados por mes"
        :lectura="lecturaIngresos"
        :cargando="cargando"
        :error="mensajeError"
        :vacio="vacia(ingresos)"
        ancho
      >
        <GraficoSerie
          :filas="ingresos"
          :series="[
            { clave: 'ingresados', nombre: 'Ingresados', color: CATEGORIAS[1]! },
            { clave: 'finalizados', nombre: 'Finalizados', color: INTERNO },
          ]"
          :formato="entero"
        />
      </GraficoCard>
      <GraficoCard
        titulo="Tiempo interno vs externo por trimestre de fin"
        :lectura="lecturaInternoExterno"
        :cargando="cargando"
        :error="mensajeError"
        :vacio="vacia(internoExterno)"
      >
        <GraficoBarras
          :filas="internoExterno"
          :etiqueta="(d) => periodo(d.trimestre)"
          :series="[
            { clave: 'dias_internos', nombre: 'Interno (Laboratorio, Logística, Bioinformática)', color: INTERNO },
            { clave: 'dias_externos', nombre: 'Externo (Paciente, Obra Social, Corea y FedEx)', color: EXTERNO },
          ]"
          :formato="dias"
          apilado
        />
      </GraficoCard>
      <GraficoCard titulo="Caja mensual" :lectura="lecturaCaja" :cargando="cargando" :error="mensajeError" :vacio="vacia(caja)">
        <GraficoBarras
          :filas="caja"
          :etiqueta="(d) => periodo(d.mes)"
          :etiqueta-eje="(d) => periodoCorto(d.mes)"
          :max-etiquetas="8"
          :series="[{ clave: 'caja', nombre: 'Ingresos', color: INTERNO }]"
          :formato="(v) => usd(v)"
        />
      </GraficoCard>
    </div>
  </section>
</template>
