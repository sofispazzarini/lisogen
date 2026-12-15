<script setup lang="ts">
/** Barras (columnas o horizontales; agrupadas o apiladas) con Unovis + ChartContainer de shadcn-vue.
 *  Las filas llegan ya ordenadas; el tooltip (ChartTooltipContent) recibe los valores formateados.
 *  En las horizontales, el valor va escrito al final de cada barra (overlay propio: ver `ubicarValores`). */
import { GroupedBar, Orientation, StackedBar } from '@unovis/ts'
import { VisAxis, VisGroupedBar, VisStackedBar, VisXYContainer } from '@unovis/vue'
import { useElementSize } from '@vueuse/core'
import { computed, onBeforeUnmount, onMounted, ref, useTemplateRef, watch } from 'vue'
import { ChartContainer, ChartTooltip, ChartTooltipContent, componentToString, type ChartConfig } from '@/components/ui/chart'
import { claro } from '../colores'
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
    /** Agrupadas: la serie cuyo valor se escribe al final (p. ej. 'p90'); por defecto, la última. */
    etiquetaClave?: string
    /** No escribir los valores en las barras horizontales. */
    sinValores?: boolean
  }>(),
  {
    apilado: false,
    horizontal: false,
    extras: () => [],
    alto: undefined,
    largoEtiqueta: 26,
    clicable: false,
    leyenda: undefined,
    etiquetaEje: undefined,
    maxEtiquetas: 12,
    etiquetaClave: undefined,
    sinValores: false,
  },
)
const emit = defineEmits<{ seleccionar: [fila: Fila] }>()

const alto = computed(() => props.alto ?? (props.horizontal ? Math.max(160, 40 * props.filas.length + 40) : 280))
/** Medio paso de margen a cada lado: con pocas categorías las barras no quedan pegadas a los bordes. */
const margenCategorias = computed<[number, number]>(() => [-0.5, props.filas.length - 0.5])
const indices = computed(() => props.filas.map((_, i) => i))
const y = computed(() => props.series.map((s) => (d: Fila) => d[s.clave] ?? 0))

/** La fila del mes del corte (`parcial`, lo marca la API) va con el color aclarado: mes incompleto. */
function color(d: Fila, i: number): string {
  const c = props.series[i]?.color ?? 'var(--chart-1)'
  const base = typeof c === 'function' ? c(d) : c
  return d.parcial ? claro(base, 45) : base
}

// ---- Valores escritos al final de las barras horizontales

const conValores = computed(() => props.horizontal && !props.sinValores)
/** Apiladas: el total de la fila; agrupadas: la serie elegida (los números ya vienen calculados de la API). */
function valorFila(d: Fila): number {
  if (props.apilado) return props.series.reduce((t, s) => t + (Number(d[s.clave]) || 0), 0)
  const clave = props.etiquetaClave ?? props.series.at(-1)?.clave
  return clave ? Number(d[clave]) || 0 : 0
}
const textosValor = computed(() => props.filas.map((d) => props.formato(valorFila(d))))

const lienzo = useTemplateRef<HTMLElement>('lienzo')
const { width: ancho } = useElementSize(lienzo)

/** Dominio de valores con lugar a la derecha para el texto más largo, así no se corta en el borde. */
const dominioValores = computed<[number, number] | undefined>(() => {
  if (!props.horizontal) return undefined
  const maximo = Math.max(0, ...props.filas.flatMap((d) => [valorFila(d), ...props.series.map((s) => Number(d[s.clave]) || 0)]))
  if (!conValores.value || maximo === 0 || ancho.value === 0) return maximo > 0 ? [0, maximo] : undefined
  const etiquetaEje = Math.max(0, ...props.filas.map((d) => Math.min(corto(props.etiqueta(d), props.largoEtiqueta).length, 28)))
  const ejeY = Math.min(180, etiquetaEje * 6.5) + 16
  const texto = Math.max(...textosValor.value.map((t) => t.length)) * 7.5 + 14
  const plot = Math.max(120, ancho.value - ejeY)
  return [0, maximo * Math.max(1.05, plot / Math.max(60, plot - texto))]
})

interface Valor {
  texto: string
  izquierda: number
  arriba: number
}
const valores = ref<Valor[]>([])
let cuadro = 0
let observador: MutationObserver | null = null

/** Lee dónde quedó dibujada cada barra (el datum que Unovis ata a cada elemento dice de qué fila es) y pone
 *  el texto a 6 px del borde derecho de la barra más larga de la fila (el total o el p90). */
function ubicarValores(): void {
  const raiz = lienzo.value
  if (!raiz || !conValores.value) {
    valores.value = []
    return
  }
  const caja = raiz.getBoundingClientRect()
  const porFila = new Map<number, DOMRect>()
  for (const el of raiz.querySelectorAll<SVGGraphicsElement>(`.${selector.value}`)) {
    // Agrupadas: el datum es la fila. Apiladas: {datum: fila, index, stacked, …}.
    const dato = (el as unknown as { __data__?: Fila }).__data__
    const fila = dato && 'datum' in dato && typeof dato.datum === 'object' ? dato.datum : dato
    let i = fila ? props.filas.indexOf(fila) : -1
    if (i < 0 && dato && typeof dato.index === 'number') i = dato.index
    const r = el.getBoundingClientRect()
    if (i < 0 || r.width === 0) continue
    const previo = porFila.get(i)
    if (!previo || r.right > previo.right) porFila.set(i, r)
  }
  valores.value = [...porFila.entries()].map(([i, r]) => ({
    texto: textosValor.value[i] ?? '',
    izquierda: r.right - caja.left + 6,
    arriba: r.top + r.height / 2 - caja.top,
  }))
}
function programar(): void {
  cancelAnimationFrame(cuadro)
  cuadro = requestAnimationFrame(ubicarValores)
}
onMounted(() => {
  if (!lienzo.value) return
  observador = new MutationObserver(programar)
  observador.observe(lienzo.value, { subtree: true, childList: true, attributes: true })
  programar()
})
onBeforeUnmount(() => {
  observador?.disconnect()
  cancelAnimationFrame(cuadro)
})
watch([ancho, () => props.filas, conValores], programar)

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

/** Agrupadas: Unovis pasa la fila. Apiladas: {datum: fila, index, stacked, …}. */
function filaDe(d: Fila): Fila {
  if ('datum' in d && typeof d.datum === 'object') return d.datum
  if ('data' in d && typeof d.data === 'object') return d.data
  return d
}

function tooltip(d: Fila): string | undefined {
  const fila = filaDe(d)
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
  props.clicable ? { [selector.value]: { click: (d: Fila) => emit('seleccionar', filaDe(d)) } } : {},
)
</script>

<template>
  <div class="grid gap-2">
  <div ref="lienzo" class="relative">
  <ChartContainer :config="config" class="aspect-auto" :style="{ height: `${alto}px` }" :class="clicable && '[&_rect]:cursor-pointer'">
    <VisXYContainer
      :data="filas"
      :height="alto"
      :x-domain="horizontal ? dominioValores : margenCategorias"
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
  <span
    v-for="(v, i) in valores"
    :key="i"
    class="text-foreground pointer-events-none absolute -translate-y-1/2 text-xs font-medium whitespace-nowrap tabular-nums"
    :style="{ left: `${v.izquierda}px`, top: `${v.arriba}px` }"
    data-valor-barra
  >{{ v.texto }}</span>
  </div>
  <Leyenda v-if="itemsLeyenda.length > 1" :items="itemsLeyenda" />
  </div>
</template>
