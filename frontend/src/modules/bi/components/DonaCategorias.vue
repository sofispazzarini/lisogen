<script setup lang="ts" generic="T">
/** Una dona con una porción de color por categoría (positivos por grupo, rechazados por Obra Social). Las
 *  proporciones las resuelve la geometría del SVG (pathLength = total); la tasa de cada categoría la manda la
 *  API y va en la leyenda y en el tooltip. */
import { computed } from 'vue'
import { CATEGORIAS } from '../colores'
import { entero } from '../formato'

const props = withDefaults(
  defineProps<{
    filas: T[]
    valor: (d: T) => number | null | undefined
    etiqueta: (d: T) => string
    etiquetaCompleta?: (d: T) => string
    detalle: (d: T) => string
    unidad: string // "positivos", "rechazados"
    colores?: readonly string[]
    /** Texto grande del centro y su rótulo (p. ej. la tasa global); por defecto, el total de `unidad`. */
    centro?: { valor: string; rotulo: string }
    /** Valor de cada categoría en la leyenda (p. ej. su tasa); por defecto, "N <unidad>". */
    principal?: (d: T) => string
    /** Cada categoría se puede tocar (drill-down): emite `seleccionar`. */
    clicable?: boolean
  }>(),
  { etiquetaCompleta: undefined, colores: () => CATEGORIAS, centro: undefined, principal: undefined, clicable: false },
)
const emit = defineEmits<{ seleccionar: [fila: T] }>()

const R = 15.9155 // circunferencia ≈ 100 en un viewBox de 42

const porciones = computed(() => {
  const valores = props.filas.map((d) => Math.max(props.valor(d) ?? 0, 0))
  const total = valores.reduce((a, b) => a + b, 0)
  const conValor = valores.filter((v) => v > 0).length
  const separacion = conValor > 1 ? total * 0.008 : 0 // hueco fino entre porciones (solo dibujo)
  let acumulado = 0
  const lista = props.filas.map((d, i) => {
    const v = valores[i]
    const p = {
      fila: d,
      valor: v,
      color: props.colores[i % props.colores.length],
      dash: `${Math.max(v - separacion, 0)} ${total}`,
      offset: -acumulado,
    }
    acumulado += v
    return p
  })
  return { lista, total }
})

function nombre(d: T): string {
  return props.etiquetaCompleta ? props.etiquetaCompleta(d) : props.etiqueta(d)
}
function linea(d: T, v: number): string {
  return `${nombre(d)}: ${entero(v)} ${props.unidad} (${props.detalle(d)})`
}
const aria = computed(
  () => `${entero(porciones.value.total)} ${props.unidad}. ` + porciones.value.lista.map((p) => linea(p.fila, p.valor)).join('; '),
)
</script>

<template>
  <div class="grid items-center gap-6 sm:grid-cols-[auto_minmax(0,1fr)]">
    <svg viewBox="0 0 42 42" class="mx-auto size-44" role="img" :aria-label="aria" data-dona>
      <circle cx="21" cy="21" :r="R" fill="none" stroke="var(--muted)" stroke-width="6" />
      <g v-if="porciones.total > 0" transform="rotate(-90 21 21)">
        <circle
          v-for="(p, i) in porciones.lista.filter((x) => x.valor > 0)"
          :key="i"
          :class="clicable && 'cursor-pointer hover:opacity-80'"
          cx="21"
          cy="21"
          :r="R"
          fill="none"
          :stroke="p.color"
          stroke-width="6"
          :pathLength="porciones.total"
          :stroke-dasharray="p.dash"
          :stroke-dashoffset="p.offset"
          data-porcion
          @click="clicable && emit('seleccionar', p.fila)"
        >
          <title>{{ linea(p.fila, p.valor) }}</title>
        </circle>
      </g>
      <template v-if="porciones.total > 0">
        <text x="21" y="19.5" text-anchor="middle" dominant-baseline="central" :class="['fill-foreground font-semibold tabular-nums', centro ? 'text-[5.5px]' : 'text-[7px]']">
          {{ centro ? centro.valor : entero(porciones.total) }}
        </text>
        <text x="21" y="25.5" text-anchor="middle" dominant-baseline="central" class="fill-muted-foreground text-[3px]">{{ centro ? centro.rotulo : unidad }}</text>
      </template>
      <text v-else x="21" y="21" text-anchor="middle" dominant-baseline="central" class="fill-muted-foreground text-[3.2px]">
        Sin {{ unidad }}
      </text>
    </svg>
    <ul class="m-0 grid list-none gap-2.5 p-0 text-sm">
      <li v-for="(p, i) in porciones.lista" :key="i" :title="nombre(p.fila)" data-leyenda-dona>
        <component
          :is="clicable ? 'button' : 'div'"
          :type="clicable ? 'button' : undefined"
          :class="[
            'flex w-full items-start gap-2 text-left',
            clicable && 'hover:bg-muted -mx-1.5 cursor-pointer rounded-md px-1.5 py-1 transition-colors',
          ]"
          :aria-label="clicable ? `Ver los estudios de ${nombre(p.fila)}` : undefined"
          @click="clicable && emit('seleccionar', p.fila)"
        >
          <span class="mt-1.5 size-2.5 shrink-0 rounded-full" :style="{ background: p.color }" aria-hidden="true" />
          <span class="grid">
            <span>
              <span class="font-medium" :class="clicable && 'underline decoration-dotted underline-offset-4'">{{ etiqueta(p.fila) }}</span>
              <span class="tabular-nums"> · {{ principal ? principal(p.fila) : `${entero(p.valor)} ${unidad}` }}</span>
            </span>
            <span class="text-muted-foreground text-xs tabular-nums">{{ detalle(p.fila) }}</span>
          </span>
        </component>
      </li>
    </ul>
  </div>
</template>
