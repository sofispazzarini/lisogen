<script setup lang="ts">
import type { Esquemas } from '@/api/cliente'
import { titulo } from '@/utils/formato'

defineProps<{ patologias: Esquemas['EvaluacionPatologia'][] }>()
</script>

<template>
  <p v-if="patologias.length && patologias.every((p) => p.resultado === 'NO_EVALUABLE')" class="suave">
    No se pudo evaluar ninguna de las patologías.
  </p>
  <ul class="lista-plana">
    <li v-for="p in patologias" :key="`${p.nombre}-${p.grupo_id}-${p.codigo}`">
      <strong>{{ p.nombre }}</strong> · {{ titulo(p.resultado) }}
      <p v-if="p.motivo" class="suave">{{ p.motivo }}</p>
    </li>
  </ul>
</template>
