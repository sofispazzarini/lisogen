<script setup lang="ts">
import type { Esquemas } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import { ETIQUETA_ESTRATEGIA, NOMBRE_PATOLOGIA_CDSS } from '@/utils/cdss'

withDefaults(
  defineProps<{
    resultado: Esquemas['CdssDiagnosticoSalida'] | null
    cargando?: boolean
    error?: string | null
    seleccionable?: boolean
    patologiaSeleccionadaId?: number | null
  }>(),
  {
    cargando: false,
    error: null,
    seleccionable: false,
    patologiaSeleccionadaId: null,
  },
)

const emit = defineEmits<{
  aplicar: [patologiaId: number]
  reintentar: []
}>()
</script>

<template>
  <div v-if="cargando || error || resultado" class="cdss-panel" aria-live="polite">
    <div class="cdss-cabecera">
      <strong>Soporte a la decisión clínica (CDSS)</strong>
      <span v-if="resultado" class="suave">
        Estrategia: {{ ETIQUETA_ESTRATEGIA[resultado.estrategia] ?? resultado.estrategia }}
      </span>
    </div>

    <p v-if="cargando" class="suave cdss-nota">
      Consultando sugerencia CDSS… (puede demorar unos segundos si el servicio estaba en reposo).
    </p>

    <div v-if="error" class="formulario">
      <Alerta tipo="error">{{ error }}</Alerta>
      <div>
        <button class="boton boton--chico" type="button" @click="emit('reintentar')">Reintentar</button>
      </div>
    </div>

    <template v-else-if="resultado">
      <Alerta v-if="!resultado.compatible" tipo="info">
        {{ resultado.mensaje || 'No compatible con patologías lisosomales.' }}
      </Alerta>

      <template v-else>
        <div class="cdss-sugerencias">
          <div class="fila">
            <span class="suave">
              {{ resultado.patologias.length > 1 ? 'Patologías sugeridas (empate):' : 'Patología sugerida:' }}
            </span>
          </div>
          <ul class="lista-plana">
            <li v-for="p in resultado.patologias" :key="p.codigo" class="fila cdss-sugerida">
              <span>
                <strong>{{ p.nombre }}</strong> <code class="codigo">{{ p.codigo }}</code>
              </span>
              <template v-if="seleccionable && p.patologia_id !== null && p.patologia_id !== undefined">
                <span v-if="patologiaSeleccionadaId === p.patologia_id" class="cdss-aplicada">Seleccionada</span>
                <button
                  v-else
                  class="boton boton--chico"
                  type="button"
                  @click="emit('aplicar', p.patologia_id)"
                >
                  Aplicar al diagnóstico
                </button>
              </template>
            </li>
          </ul>
        </div>

        <div v-if="resultado.ranking.length" class="tabla-contenedor">
          <table class="tabla tabla--apilable">
            <thead>
              <tr>
                <th>Patología</th>
                <th>Puntaje</th>
                <th>Cardinales</th>
                <th>Síntomas</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="r in resultado.ranking" :key="r.codigo">
                <td>{{ NOMBRE_PATOLOGIA_CDSS[r.codigo] ?? r.codigo }} <code class="codigo">{{ r.codigo }}</code></td>
                <td data-etiqueta="Puntaje">{{ r.puntaje }}</td>
                <td data-etiqueta="Cardinales">{{ r.cardinales_coincidentes }}</td>
                <td data-etiqueta="Síntomas">{{ r.sintomas_coincidentes }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>

      <p class="suave cdss-nota">
        Sugerencia orientativa del CDSS. No constituye un diagnóstico confirmado ni reemplaza el criterio clínico.
      </p>
    </template>
  </div>
</template>

<style scoped>
.cdss-panel {
  display: grid;
  gap: 10px;
  padding: 14px;
  border: 1px solid var(--color-borde);
  border-radius: var(--radio-panel);
  background: var(--color-superficie-2);
}
.cdss-cabecera {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  font-size: 0.92rem;
}
.cdss-sugerencias {
  display: grid;
  gap: 6px;
}
.cdss-sugerida {
  justify-content: space-between;
}
.cdss-aplicada {
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--color-acento);
}
.cdss-nota {
  margin: 0;
  font-size: 0.85rem;
}
</style>
