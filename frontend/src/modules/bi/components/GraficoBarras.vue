<script setup lang="ts">
/** Barras (columnas o horizontales; agrupadas o apiladas) con Unovis + ChartContainer de shadcn-vue.
 *  Las filas llegan ya ordenadas; el tooltip (ChartTooltipContent) recibe los valores formateados. */
import { GroupedBar, Orientation, StackedBar } from '@unovis/ts'
import { VisAxis, VisGroupedBar, VisStackedBar, VisXYContainer } from '@unovis/vue'
import { computed } from 'vue'
import { ChartContainer, ChartTooltip, ChartTooltipContent, componentToString, type ChartConfig } from '@/components/ui/chart'
import { corto, eje } from '../formato'
import Leyenda from './Leyenda.vue'

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Fila = Record<string, any>

export interface SerieBarra {
  clave: string
  nombre: string
  color: string | ((d: Fila) => string)
}

export interface Extra {
  clave: string
  nombre: string
  valor: (d: Fila) => string
}

const props = withDefaults(
  defineProps<{
    filas: Fila[]
    etiqueta: (d: Fila) => string
    etiquetaEje?: (d: Fila) => string
    /** Máximo de etiquetas en el eje de categorías vertical (las tarjetas angostas usan menos). */
    maxEtiquetas?: number
    series: SerieBarra[]
    formato: (v: number | null) => string
    apilado?: boolean
    horizontal?: boolean
    extras?: Extra[]
    alto?: number
    largoEtiqueta?: number
    clicable?: boolean
    leyenda?: { nombre: string; color: string }[]
  }>(),
  { apilado: false, horizontal: false, extras: () => [], alto: undefined, largoEtiqueta: 26, clicable: false, leyenda: undefined, etiquetaEje: undefined, maxEtiquetas: 12 },
)
const emit = defineEmits<{ seleccionar: [fila: Fila] }>()

const alto = computed(() => props.alto ?? (props.horizontal ? Math.max(160, 40 * props.filas.length + 40) : 280))
/** Medio paso de margen a cada lado: con pocas categorías las barras no quedan pegadas a los bordes. */
const margenCategorias = computed<[number, number]>(() => [-0.5, props.filas.length - 0.5])
const indices = computed(() => props.filas.map((_, i) => i))
const y = computed(() => props.series.map((s) => (d: Fila) => d[s.clave] ?? 0))

function color(d: Fila, i: number): string {
  const c = props.series[i]?.color ?? 'var(--chart-1)'
  return typeof c === 'function' ? c(d) : c
}

const config = computed<ChartConfig>(() => ({
  ...Object.fromEntries(props.series.map((s) => [s.clave, { label: s.nombre, color: typeof s.color === 'string' ? s.color : undefined }])),
  ...Object.fromEntries(props.extras.map((e) => [e.clave, { label: e.nombre }])),
}))

function textoEje(tick: number | Date): string {
  const fila = props.filas[Number(tick)]
  return fila ? corto((props.etiquetaEje ?? props.etiqueta)(fila), props.largoEtiqueta) : ''
}

/** Para ejes de tiempo con muchas columnas: una etiqueta cada tanto. */
const ticksX = computed(() => {
  const n = props.filas.length
  const paso = n > props.maxEtiquetas ? Math.ceil(n / props.maxEtiquetas) : 1
  return indices.value.filter((i) => i % paso === 0)
})

const base = componentToString(config.value, ChartTooltipContent, { labelKey: '__etiqueta' } as never)

function tooltip(d: Fila): string | undefined {
  const fila = 'data' in d && typeof d.data === 'object' ? d.data : d
  const formateada: Fila = { __etiqueta: props.etiqueta(fila) }
  for (const s of props.series) formateada[s.clave] = props.formato(fila[s.clave] ?? null)
  for (const e of props.extras) formateada[e.clave] = e.valor(fila)
  return base?.(formateada, 0)
}

const itemsLeyenda = computed(
  () => props.leyenda ?? props.series.filter((s) => typeof s.color === 'string').map((s) => ({ nombre: s.nombre, color: s.color as string })),
)

const selector = computed(() => (props.apilado ? StackedBar.selectors.bar : GroupedBar.selectors.bar))
const eventos = computed(() =>
  props.clicable ? { [selector.value]: { click: (d: Fila) => emit('seleccionar', 'data' in d && typeof d.data === 'object' ? d.data : d) } } : {},
)
</script>

<template>
  <div class="grid gap-2">
  <ChartContainer :config="config" class="aspect-auto" :style="{ height: `${alto}px` }" :class="clicable && '[&_rect]:cursor-pointer'">
    <VisXYContainer
      :data="filas"
      :height="alto"
      :x-domain="horizontal ? undefined : margenCategorias"
      :y-domain="horizontal ? margenCategorias : undefined"
      :y-direction="horizontal ? 'south' : undefined"
      :padding="{ top: 8 }"
    >
      <VisStackedBar
        v-if="apilado"
        :x="(_d: Fila, i: number) => i"
        :y="y"
        :color="color"
        :orientation="horizontal ? Orientation.Horizontal : Orientation.Vertical"
        :rounded-corners="3"
        :bar-padding="0.25"
        :bar-max-width="horizontal ? 28 : 72"
        :events="eventos"
      />
      <VisGroupedBar
        v-else
        :x="(_d: Fila, i: number) => i"
        :y="y"
        :color="color"
        :orientation="horizontal ? Orientation.Horizontal : Orientation.Vertical"
        :rounded-corners="3"
        :group-padding="0.2"
        :group-max-width="horizontal ? 40 : 72"
        :bar-padding="0.1"
        :events="eventos"
      />
      <template v-if="horizontal">
        <VisAxis type="y" :tick-values="indices" :tick-format="textoEje" :tick-text-width="180" :tick-line="false" :domain-line="false" :grid-line="false" />
        <VisAxis type="x" :tick-format="(v: number | Date) => eje(formato)(Number(v))" :num-ticks="4" :tick-line="false" :domain-line="false" />
      </template>
      <template v-else>
        <VisAxis type="x" :tick-values="ticksX" :tick-format="textoEje" :tick-line="false" :domain-line="false" :grid-line="false" />
        <VisAxis type="y" :tick-format="(v: number | Date) => eje(formato)(Number(v))" :num-ticks="4" :tick-line="false" :domain-line="false" />
      </template>
      <ChartTooltip :triggers="{ [selector]: tooltip }" />
    </VisXYContainer>
  </ChartContainer>
  <Leyenda v-if="itemsLeyenda.length > 1" :items="itemsLeyenda" />
  </div>
</template>
