<script setup lang="ts">
import { computed } from 'vue'
import { api, ok } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import Estado from '@/components/Estado.vue'
import { usarCarga } from '@/utils/composables'
import { fecha } from '@/utils/formato'

const props = defineProps<{ id: string }>()
const pid = computed(() => Number(props.id))

const { datos: historia, cargando, error } = usarCarga(() =>
  ok(api.GET('/medico/historias-compartidas/{paciente_id}', { params: { path: { paciente_id: pid.value } } })),
)
</script>

<template>
  <section class="pagina">
    <Estado :cargando="cargando" :error="error">
      <template v-if="historia">
        <div class="encabezado">
          <div>
            <h1>{{ historia.nombre }} {{ historia.apellido }}</h1>
            <p>Nacimiento {{ fecha(historia.fecha_nacimiento) }} · Acceso desde {{ fecha(historia.otorgado_at) }}</p>
          </div>
          <RouterLink to="/medico/historias-compartidas" class="boton">Volver</RouterLink>
        </div>
        <Alerta tipo="info">
          El Paciente te dio acceso sólo de lectura a su historia clínica. Podés perderlo cuando él lo quite. Esta
          consulta queda registrada.
        </Alerta>
        <div class="tarjeta">
          <h2>Síntomas</h2>
          <p v-if="historia.sintomas.length">{{ historia.sintomas.map((s) => s.termino).join(', ') }}</p>
          <p v-else class="vacio">No tiene síntomas cargados.</p>
          <h2 style="margin-top: 16px">Historia clínica</h2>
          <p style="white-space: pre-line">{{ historia.resumen_historia_clinica }}</p>
        </div>
      </template>
    </Estado>
  </section>
</template>