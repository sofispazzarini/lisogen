<script setup lang="ts">
import type { Esquemas } from '@/api/cliente'
import DesgloseResultado from '@/components/DesgloseResultado.vue'
import { fechaHora, titulo } from '@/utils/formato'

defineProps<{ resultado: Esquemas['ResultadoSalida'] }>()

const TEXTO: Record<Esquemas['TipoResultado'], string> = {
  POSITIVO: 'Se identificaron variantes patogénicas compatibles con la sospecha clínica.',
  NEGATIVO: 'No se identificaron variantes patogénicas en los genes analizados.',
  NO_CONCLUYENTE: 'Se identificaron variantes de significado incierto. Tu Médico Tratante te va a orientar sobre los próximos pasos.',
}
</script>

<template>
  <div class="resultado">
    <div v-if="resultado.formato === 'POR_PATOLOGIA'">
      <h3>Evaluación por patología</h3>
      <DesgloseResultado :patologias="resultado.patologias ?? []" />
    </div>
    <div v-else-if="resultado.tipo" class="tipo" :class="`tipo--${resultado.tipo}`">
      <span v-if="resultado.formato === 'LOCAL'">Conclusión local de LisoGen</span>
      <strong>{{ titulo(resultado.tipo) }}</strong>
      <span>{{ TEXTO[resultado.tipo] }}</span>
    </div>
    <section v-if="resultado.secundarios">
      <h3>Hallazgos secundarios</h3>
      <p v-if="resultado.secundarios.estado === 'NO_CONCLUYENTE'">Evaluación no concluyente por falta de datos.</p>
      <p v-else-if="resultado.secundarios.estado === 'PARCIAL'">Evaluación parcial.</p>
      <p v-else-if="!resultado.secundarios.hallazgos.length">Sin hallazgos.</p>
      <ul v-if="resultado.secundarios.hallazgos.length" class="lista-plana">
        <li v-for="(h, i) in resultado.secundarios.hallazgos" :key="i">
          <strong>{{ h.gen }}</strong> <code>{{ h.hgvs_c }}</code>
          · {{ h.condicion }} · {{ titulo(h.herencia) }} · {{ h.copias }} copia(s)
        </li>
      </ul>
      <ul v-if="resultado.secundarios.no_evaluables.length" class="lista-plana">
        <li v-for="g in resultado.secundarios.no_evaluables" :key="g.gen">
          <strong>{{ g.gen }}</strong> · No evaluable. {{ g.motivo }}
        </li>
      </ul>
    </section>
    <p class="suave">Confirmado el {{ fechaHora(resultado.confirmado_at) }}.</p>
    <div class="tabla-contenedor">
      <table v-if="resultado.variantes.length" class="tabla tabla--apilable">
        <thead><tr><th>Gen</th><th>Variante</th><th>Clasificación</th><th></th></tr></thead>
        <tbody>
          <tr v-for="v in resultado.variantes" :key="`${v.gen}-${v.nomenclatura}`">
            <td><strong>{{ v.gen }}</strong></td>
            <td data-etiqueta="Variante"><code>{{ v.nomenclatura }}</code></td>
            <td data-etiqueta="Clasificación">
              <template v-if="v.clasificacion_apigen">
                Bioinformático: {{ titulo(v.clasificacion) }} · Apigen: {{ titulo(v.clasificacion_apigen) }}
              </template>
              <template v-else>{{ titulo(v.clasificacion) }}</template>
            </td>
            <td>
              <span v-if="v.hallazgo_secundario" class="suave">
                {{ resultado.formato === 'HISTORICO' || !resultado.formato ? 'Hallazgo secundario' : 'Gen secundario solicitado' }}
              </span>
              <span v-if="v.copias"> · {{ v.copias }} copia(s)</span>
              <span v-if="v.fase"> · Fase {{ v.fase }}</span>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-else class="suave">No se identificaron Variantes en los genes analizados.</p>
    </div>
    <a v-if="resultado.pdf_url" class="boton boton--primario" :href="resultado.pdf_url" target="_blank" rel="noopener">Descargar el informe (PDF)</a>
    <small class="suave">El enlace de descarga es privado y vence en pocos minutos.</small>
  </div>
</template>

<style scoped>
.resultado { display: grid; gap: 12px; justify-items: start; }
.resultado .tabla-contenedor { width: 100%; }
.tipo { display: grid; gap: 2px; padding: 14px; border-radius: var(--radio); width: 100%; }
.tipo strong { font-size: 1.2rem; }
.tipo--POSITIVO { background: var(--tono-alerta-fondo); color: var(--tono-alerta-texto); }
.tipo--NEGATIVO { background: var(--tono-exito-fondo); color: var(--tono-exito-texto); }
.tipo--NO_CONCLUYENTE { background: var(--tono-accion-fondo); color: var(--tono-accion-texto); }
</style>
