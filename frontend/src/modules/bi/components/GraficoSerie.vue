<script setup lang="ts">
/** Serie de tiempo (líneas o área apilada) con Unovis + ChartContainer. Las filas llegan en orden cronológico
 *  y con una columna `periodo`; el tooltip muestra los valores ya formateados. En las líneas, el mes del corte
 *  (`parcial`, lo marca la API) se dibuja con un punto hueco: el mes todavía no terminó. */
import { VisArea, VisAxis, VisLine, VisScatter, VisXYContainer } from '@unovis/vue'
import { computed } from 'vue'
import { ChartContainer, ChartCrosshair, ChartTooltip, ChartTooltipContent, componentToString, type ChartConfig } from '@/components/ui/chart'
import { eje, periodo, periodoCorto } from '../formato'
import Leyenda from './Leyenda.vue'

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Fila = Record<string, any>

export interface SerieLinea {
  clave: string
  nombre: string
  color: string
}

const props = withDefaults(
  defineProps<{
    filas: Fila[]
    series: SerieLinea[]
    formato: (v: number | null) => string
    tipo?: 'linea' | 'area'
    alto?: number
  }>(),
  { tipo: 'linea', alto: 280 },
)

const y = computed(() => props.series.map((s) => (d: Fila) => d[s.clave] ?? 0))
const colores = computed(() => props.series.map((s) => s.color))
const config = computed<ChartConfig>(() =>
  Object.fromEntries(props.series.map((s) => [s.clave, { label: s.nombre, color: s.color }])),
)

const ticks = computed(() => {
  const n = props.filas.length
  const paso = n > 12 ? Math.ceil(n / 12) : 1
  return props.filas.map((_, i) => i).filter((i) => i % paso === 0)
})

function etiquetaEje(tick: number | Date): string {
  const f = props.filas[Number(tick)]
  return f ? periodoCorto(String(f.periodo)) : ''
}

const base = componentToString(config.value, ChartTooltipContent, { labelKey: '__etiqueta' } as never)

function tooltip(d: Fila): string {
  const fila = 'data' in d && typeof d.data === 'object' ? d.data : d
  const formateada: Fila = { __etiqueta: periodo(String(fila.periodo)) }
  for (const s of props.series) formateada[s.clave] = props.formato(fila[s.clave] ?? null)
  return base?.(formateada, 0) ?? ''
}
</script>

<template>
  <div class="grid gap-2">
    <ChartContainer :config="config" class="aspect-auto" :style="{ height: `${alto}px` }" cursor>
      <VisXYContainer :data="filas" :height="alto" :padding="{ top: 8 }">
        <VisArea v-if="tipo === 'area'" :x="(_d: Fila, i: number) => i" :y="y" :color="colores" :opacity="0.85" />
        <template v-else>
          <VisLine :x="(_d: Fila, i: number) => i" :y="y" :color="colores" :line-width="2.5" />
          <VisScatter
            v-for="s in series"
            :key="s.clave"
            :x="(_d: Fila, i: number) => i"
            :y="(d: Fila) => d[s.clave] ?? 0"
            :size="(d: Fila) => (d.parcial ? 11 : 0)"
            color="var(--card)"
            :stroke-color="s.color"
            :stroke-width="2.5"
          />
        </template>
        <VisAxis type="x" :tick-values="ticks" :tick-format="etiquetaEje" :tick-line="false" :domain-line="false" :grid-line="false" />
        <VisAxis type="y" :tick-format="(v: number | Date) => eje(formato)(Number(v))" :num-ticks="4" :tick-line="false" :domain-line="false" />
        <ChartTooltip />
        <ChartCrosshair :template="tooltip" :color="colores" />
      </VisXYContainer>
    </ChartContainer>
    <Leyenda :items="series" />
  </div>
</template>
