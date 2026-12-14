<script setup lang="ts">
/** Positividad por sospecha familiar contra clínica: dos números grandes y la razón, que calcula la API
 *  (KPI razon_familiar_clinica; null si alguna de las dos no tiene finalizados). */
import { computed } from 'vue'
import { decimal, entero, pct } from '../formato'

interface Sospecha {
  tipo_sospecha: string
  finalizados: number
  positivos: number
  tasa: number | null
}

const props = defineProps<{ filas: Sospecha[]; razon: number | null }>()

const ORDEN = ['Familiar', 'Clínica']
const columnas = computed(() =>
  ORDEN.map((tipo) => props.filas.find((f) => f.tipo_sospecha === tipo)).filter((f): f is Sospecha => !!f),
)
</script>

<template>
  <div class="grid gap-5" data-comparacion>
    <dl class="grid grid-cols-2 gap-4">
      <div
        v-for="(c, i) in columnas"
        :key="c.tipo_sospecha"
        class="grid gap-1 rounded-md border p-4"
        :class="i === 0 ? 'border-chart-3/50 bg-chart-3/5' : 'border-border'"
      >
        <dt class="text-muted-foreground text-sm font-medium">{{ c.tipo_sospecha }}</dt>
        <dd class="text-4xl font-semibold tabular-nums" :class="i === 0 ? 'text-chart-3' : 'text-foreground'">
          {{ pct(c.tasa) }}
        </dd>
        <dd class="text-muted-foreground text-xs">
          {{ entero(c.positivos) }} positivos de {{ entero(c.finalizados) }} finalizados
        </dd>
      </div>
    </dl>
    <p v-if="razon !== null" class="text-base" data-razon>
      El cribado familiar encuentra <strong class="text-chart-3 tabular-nums">{{ decimal(razon) }} veces</strong> más
      positivos.
    </p>
    <p v-else class="text-muted-foreground text-sm">No hay finalizados de los dos tipos para comparar.</p>
  </div>
</template>
