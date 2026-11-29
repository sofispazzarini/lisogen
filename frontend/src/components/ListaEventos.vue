<script setup lang="ts">
import type { Esquemas } from '@/api/cliente'
import { fechaHora } from '@/utils/formato'

/** Línea de tiempo de cambios (auditoría): qué cambió, quién y cuándo. Llega ordenada, más reciente primero. */
withDefaults(
  defineProps<{ eventos: Esquemas['EventoAuditoria'][]; mostrarReferencia?: boolean; vacio?: string }>(),
  { mostrarReferencia: false, vacio: 'Sin cambios registrados.' },
)
</script>

<template>
  <ol v-if="eventos.length" class="eventos">
    <li v-for="e in eventos" :key="e.clave" :class="{ consulta: e.es_consulta }">
      <div class="cabecera">
        <strong>{{ e.descripcion }}</strong>
        <span v-if="mostrarReferencia" class="suave"> · {{ e.referencia }}</span>
      </div>
      <span class="suave">{{ fechaHora(e.fecha) }} · {{ e.usuario }}</span>
      <p v-if="e.motivo" class="motivo">{{ e.motivo }}</p>
      <ul v-if="e.cambios.length" class="cambios">
        <li v-for="c in e.cambios" :key="c.campo">
          <span class="suave">{{ c.etiqueta }}:</span>&nbsp;<del>{{ c.antes ?? '(vacío)' }}</del> → <ins>{{ c.despues ?? '(vacío)' }}</ins>
        </li>
      </ul>
    </li>
  </ol>
  <p v-else class="suave">{{ vacio }}</p>
</template>

<style scoped>
.eventos { margin: 0; padding: 0 0 0 14px; border-left: 2px solid var(--color-borde); display: grid; gap: 12px; list-style: none; }
.eventos > li { position: relative; display: grid; gap: 2px; }
.eventos > li::before { content: ''; position: absolute; left: -20px; top: 7px; width: 10px; height: 10px; border-radius: 50%; background: var(--color-primario); }
.eventos > li.consulta::before { background: var(--color-borde); }
.motivo { margin: 2px 0 0; white-space: pre-line; }
.cambios { margin: 4px 0 0; padding: 0; list-style: none; display: grid; gap: 2px; font-size: 14px; }
.cambios del { color: var(--tono-error-texto); }
.cambios ins { color: var(--tono-exito-texto); text-decoration: none; }
</style>
