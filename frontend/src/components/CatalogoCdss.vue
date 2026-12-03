<script setup lang="ts">
import type { Esquemas } from '@/api/cliente'

defineProps<{
  patologias: Esquemas['CdssPatologiaSalida'][]
}>()
</script>

<template>
  <div class="grilla-2">
    <article v-for="p in patologias" :key="p.codigo" class="tarjeta">
      <div class="encabezado">
        <h3>{{ p.nombre }}</h3>
        <code class="codigo">{{ p.codigo }}</code>
      </div>
      <ul class="lista-plana">
        <li v-for="s in p.sintomas" :key="s.snomed_codigo" class="fila cdss-sintoma">
          <span>
            <strong v-if="s.es_cardinal">{{ s.termino }}</strong>
            <template v-else>{{ s.termino }}</template>
            <small class="suave"> ({{ s.snomed_codigo }})</small>
          </span>
          <span class="cdss-rol" :class="s.es_cardinal ? 'cdss-rol--cardinal' : 'cdss-rol--secundario'">
            {{ s.es_cardinal ? 'Cardinal' : 'Secundario' }}
          </span>
        </li>
      </ul>
    </article>
  </div>
</template>

<style scoped>
.cdss-sintoma {
  justify-content: space-between;
}
.cdss-rol {
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
}
.cdss-rol--cardinal {
  background: var(--tono-progreso-fondo);
  color: var(--tono-progreso-texto);
}
.cdss-rol--secundario {
  background: var(--tono-neutro-fondo);
  color: var(--tono-neutro-texto);
}
</style>
