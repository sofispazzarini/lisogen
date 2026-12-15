<script setup lang="ts" generic="T">
/** Una dona chica por categoría para tasas que no suman 100 % (positividad, rechazo): el arco es la tasa que
 *  manda la API (pathLength=100, así se usa tal cual) y el resto del anillo queda gris. */
import { INTERNO } from '../colores'
import { pct } from '../formato'

const props = withDefaults(
  defineProps<{
    filas: T[]
    etiqueta: (d: T) => string
    etiquetaCompleta?: (d: T) => string
    tasa: (d: T) => number | null | undefined
    detalle: (d: T) => string
    extra?: (d: T) => string | null
    queMide?: string // "positivos", "rechazados": para el texto accesible
    color?: string
  }>(),
  { etiquetaCompleta: undefined, extra: undefined, queMide: '', color: INTERNO },
)

const R = 15.9155 // circunferencia ≈ 100 en un viewBox de 42
function nombre(d: T): string {
  return props.etiquetaCompleta ? props.etiquetaCompleta(d) : props.etiqueta(d)
}
function arco(d: T): string {
  const t = props.tasa(d)
  return typeof t === 'number' ? `${Math.min(Math.max(t, 0), 100)} 100` : '0 100'
}
function aria(d: T): string {
  return `${nombre(d)}: ${pct(props.tasa(d))} ${props.queMide}, ${props.detalle(d)}`.replace(/\s+,/, ',')
}
</script>

<template>
  <!-- Una columna por dona (hasta 5) desde sm; en pantallas chicas, de a 3. -->
  <ul
    class="m-0 grid list-none grid-cols-3 gap-x-2 gap-y-5 p-0 sm:[grid-template-columns:var(--columnas)]"
    :style="{ '--columnas': `repeat(${Math.min(Math.max(filas.length, 1), 5)}, minmax(0, 1fr))` }"
  >
    <li v-for="(d, i) in filas" :key="i" class="grid justify-items-center gap-1 text-center" :title="nombre(d)" data-dona>
      <svg viewBox="0 0 42 42" class="size-20 sm:size-[5.5rem]" role="img" :aria-label="aria(d)">
        <circle cx="21" cy="21" :r="R" fill="none" stroke="var(--muted)" stroke-width="5" />
        <circle
          cx="21"
          cy="21"
          :r="R"
          fill="none"
          :stroke="color"
          stroke-width="5"
          pathLength="100"
          :stroke-dasharray="arco(d)"
          transform="rotate(-90 21 21)"
        />
        <text x="21" y="21" text-anchor="middle" dominant-baseline="central" class="fill-foreground text-[7px] font-semibold tabular-nums">
          {{ pct(tasa(d)) }}
        </text>
      </svg>
      <span class="text-sm leading-tight font-medium">{{ etiqueta(d) }}</span>
      <span class="text-muted-foreground text-xs tabular-nums">{{ detalle(d) }}</span>
      <span v-if="extra && extra(d)" class="text-muted-foreground text-xs tabular-nums">{{ extra(d) }}</span>
    </li>
  </ul>
</template>
