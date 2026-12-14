<script setup lang="ts">
import { computed } from 'vue'
import { Card, CardContent } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import { unidadVisible, valorKpi } from '../formato'
import type { Kpi } from '../tipos'

const props = defineProps<{ kpi: Kpi; alerta?: boolean; nota?: string | null }>()

const valor = computed(() => valorKpi(props.kpi))
const unidad = computed(() => unidadVisible(props.kpi))
const esTexto = computed(() => typeof props.kpi.valor === 'string')
const contexto = computed(() => props.nota ?? props.kpi.contexto)
</script>

<template>
  <Card
    :class="cn('gap-2 py-4', alerta && 'border-alerta/60 bg-alerta/5')"
    :data-kpi="kpi.id"
    :data-alerta="alerta ? 'si' : undefined"
  >
    <CardContent class="grid gap-1 px-4">
      <p class="text-muted-foreground text-sm font-medium">{{ kpi.titulo }}</p>
      <p :class="cn('font-semibold tracking-tight tabular-nums', esTexto ? 'text-lg leading-snug' : 'text-3xl', alerta && 'text-alerta')">
        {{ valor }}
        <span v-if="unidad" class="text-muted-foreground text-sm font-normal">{{ unidad }}</span>
      </p>
      <p v-if="contexto" class="text-muted-foreground text-xs">{{ contexto }}</p>
    </CardContent>
  </Card>
</template>
