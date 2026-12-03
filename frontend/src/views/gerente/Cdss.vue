<script setup lang="ts">
import { ref, watch } from 'vue'
import { api, ok, type Esquemas } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import CatalogoCdss from '@/components/CatalogoCdss.vue'
import Estado from '@/components/Estado.vue'
import { ETIQUETA_ESTRATEGIA, type EstrategiaCdss } from '@/utils/cdss'
import { usarAccion, usarCarga } from '@/utils/composables'

const { datos: config, cargando, error, recargar } = usarCarga(() => ok(api.GET('/gerente/cdss')))
const {
  datos: catalogo,
  cargando: cargandoCatalogo,
  error: errorCatalogo,
} = usarCarga(() => ok(api.GET('/gerente/cdss/patologias')))

const estrategiaElegida = ref<EstrategiaCdss>('MAYOR_CANTIDAD_CARDINALES')
const saludActual = ref<Esquemas['CdssSaludSalida'] | null>(null)

watch(config, (c) => {
  if (c) {
    estrategiaElegida.value = c.estrategia
    saludActual.value = c.salud
  }
})

const accionEstrategia = usarAccion()
const accionSalud = usarAccion()

async function guardarEstrategia(): Promise<void> {
  const r = await accionEstrategia.ejecutar(
    () => ok(api.PUT('/gerente/cdss/estrategia', { body: { estrategia: estrategiaElegida.value } })),
    'Estrategia actualizada para todo el grupo.',
  )
  if (r && config.value) {
    config.value = { ...config.value, cliente: r.cliente, estrategia: r.estrategia }
  }
}

async function verificarSalud(): Promise<void> {
  const s = await accionSalud.ejecutar(() => ok(api.GET('/gerente/cdss/salud')))
  if (s) saludActual.value = s
}
</script>

<template>
  <section class="pagina">
    <div class="encabezado">
      <div>
        <h1>CDSS · Soporte clínico</h1>
        <p>Configuración global de la estrategia de evaluación y catálogo de referencia del Módulo 4 (genExoma).</p>
      </div>
    </div>

    <Estado :cargando="cargando" :error="error">
      <div v-if="config" class="grilla-2">
        <div class="tarjeta formulario">
          <div class="encabezado">
            <h2>Estado del servicio</h2>
            <button
              class="boton boton--chico"
              type="button"
              :disabled="accionSalud.enCurso.value"
              @click="verificarSalud"
            >
              {{ accionSalud.enCurso.value ? 'Verificando…' : 'Verificar estado (/health)' }}
            </button>
          </div>
          <dl>
            <div class="dato">
              <dt>Modo</dt>
              <dd>{{ config.modo === 'api' ? 'API real (genExoma)' : 'Simulado (mock)' }}</dd>
            </div>
            <div class="dato">
              <dt>Grupo / cliente</dt>
              <dd>{{ config.cliente }}</dd>
            </div>
            <div class="dato">
              <dt>Servicio</dt>
              <dd>
                <span :class="saludActual?.disponible ? 'cdss-ok' : 'cdss-caido'">
                  {{ saludActual?.disponible ? 'Disponible' : 'No disponible' }}
                </span>
                <small class="suave"> ({{ saludActual?.status ?? '—' }})</small>
              </dd>
            </div>
            <div class="dato">
              <dt>Base de datos</dt>
              <dd>{{ saludActual?.db ?? '—' }}</dd>
            </div>
          </dl>
          <Alerta v-if="saludActual?.detalle" tipo="info">{{ saludActual.detalle }}</Alerta>
          <Alerta v-if="accionSalud.error.value" tipo="error">{{ accionSalud.error.value }}</Alerta>
        </div>

        <form class="tarjeta formulario" @submit.prevent="guardarEstrategia">
          <h2>Estrategia de evaluación</h2>
          <p class="suave">
            Define cómo el CDSS desempata y sugiere patologías. El cambio afecta a todas las consultas de LisoGen.
          </p>
          <fieldset class="campo">
            <legend>Estrategia activa</legend>
            <label v-for="e in config.estrategias" :key="e.codigo" class="cdss-opcion">
              <input v-model="estrategiaElegida" type="radio" :value="e.codigo" />
              <span>
                <strong>{{ ETIQUETA_ESTRATEGIA[e.codigo] ?? e.codigo }}</strong>
                <small class="suave" style="display: block">{{ e.descripcion }}</small>
              </span>
            </label>
          </fieldset>
          <Alerta v-if="accionEstrategia.error.value" tipo="error">{{ accionEstrategia.error.value }}</Alerta>
          <Alerta v-if="accionEstrategia.exito.value" tipo="exito">{{ accionEstrategia.exito.value }}</Alerta>
          <div class="fila">
            <button
              class="boton boton--primario"
              type="submit"
              :disabled="accionEstrategia.enCurso.value || estrategiaElegida === config.estrategia"
            >
              {{ accionEstrategia.enCurso.value ? 'Guardando…' : 'Guardar estrategia' }}
            </button>
            <button class="boton" type="button" @click="recargar">Recargar</button>
          </div>
        </form>
      </div>
    </Estado>

    <div class="tarjeta formulario">
      <h2>Catálogo de referencia del CDSS</h2>
      <p class="suave">
        Solo lectura: patologías lisosomales y síntomas SNOMED CT que utiliza el servicio CDSS. No modifica el
        catálogo local de LisoGen.
      </p>
      <Estado :cargando="cargandoCatalogo" :error="errorCatalogo">
        <CatalogoCdss v-if="catalogo" :patologias="catalogo" />
      </Estado>
    </div>
  </section>
</template>

<style scoped>
.cdss-opcion {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 6px 0;
  cursor: pointer;
}
.cdss-ok {
  color: var(--color-acento);
  font-weight: 600;
}
.cdss-caido {
  color: var(--color-urgente);
  font-weight: 600;
}
</style>
