<script setup lang="ts">
import type { Esquemas } from '@/api/cliente'
import ListaEventos from './ListaEventos.vue'

/** Historial de cada extracción del Estudio (la más reciente primero). */
defineProps<{ muestras: Esquemas['MuestraHistorial'][] }>()
</script>

<template>
  <div v-for="m in muestras" :key="m.id" class="muestra">
    <h3>Extracción N.º {{ m.nro_extraccion }} <span class="suave">· {{ m.estado_etiqueta }}</span></h3>
    <ListaEventos :eventos="m.historial" />
  </div>
</template>

<style scoped>
.muestra + .muestra { margin-top: 16px; }
h3 { margin: 0 0 8px; font-size: 1rem; }
</style>
