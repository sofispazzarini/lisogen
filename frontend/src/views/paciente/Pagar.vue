<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, multipart, ok, sinSerializar } from '@/api/cliente'
import Alerta from '@/components/Alerta.vue'
import Estado from '@/components/Estado.vue'
import { usarAccion, usarCarga } from '@/utils/composables'
import { usd } from '@/utils/formato'

const props = defineProps<{ id: string }>()
const router = useRouter()
const route = useRoute()
const path = computed(() => ({ params: { path: { estudio_id: Number(props.id) } } }))

const estudio = usarCarga(() => ok(api.GET('/paciente/estudios/{estudio_id}', path.value)))
const { datos: misCupones } = usarCarga(() => ok(api.GET('/paciente/cupones')))
const mp = usarCarga(async () => {
  const respuesta = route.query.mercadopago
    ? await ok(api.POST('/paciente/estudios/{estudio_id}/mercadopago/verificar', path.value))
    : await ok(api.GET('/paciente/estudios/{estudio_id}/mercadopago', path.value))
  if (route.query.mercadopago && respuesta.estado === 'acreditado') await estudio.recargar()
  return respuesta
})
const p = computed(() => estudio.datos.value?.presupuesto ?? null)
const puedePagar = computed(() => estudio.datos.value?.estado === 'POR_PAGAR' && p.value && !p.value.pagado)
const mpPendiente = computed(() => mp.datos.value?.estado === 'pendiente')
const admiteCupon = computed(
  () => p.value && !p.value.cupon_codigo && p.value.modalidad !== 'OBRA_SOCIAL' && !p.value.pagado && !mpPendiente.value &&
    ['POR_PAGAR', 'PENDIENTE_AUTORIZACION'].includes(estudio.datos.value?.estado ?? ''),
)

// E9 Aplicar Cupón: por código o subiendo el PDF con el QR
const codigo = ref('')
const pdf = ref<File | null>(null)
const cupon = usarAccion()
async function aplicar(): Promise<void> {
  const r = await cupon.ejecutar(
    () =>
      ok(
        api.POST('/paciente/estudios/{estudio_id}/cupon', {
          ...path.value,
          // eslint-disable-next-line @typescript-eslint/no-explicit-any
          body: multipart({ codigo: codigo.value.trim(), archivo: pdf.value }) as any,
          ...sinSerializar,
        }),
      ),
    'Cupón aplicado.',
  )
  if (r) {
    codigo.value = ''
    pdf.value = null
    await estudio.recargar()
    await mp.recargar()
  }
}

// E8 Pagar (simulado, un solo pago)
const pago = usarAccion()
async function pagar(): Promise<void> {
  const r = await pago.ejecutar(() => ok(api.POST('/paciente/estudios/{estudio_id}/pagar', path.value)))
  if (r) await router.push(`/paciente/estudios/${props.id}?pagado=1`)
  else await mp.recargar()
}

const accionMp = usarAccion()
const mensajeCancelacion = ref('')
const simulacionIntento = ref<string | null>(null)
const pesos = new Intl.NumberFormat('es-AR', { style: 'currency', currency: 'ARS', currencyDisplay: 'code' })

async function iniciarMp(): Promise<void> {
  mensajeCancelacion.value = ''
  const ventana = window.open('', '_blank')
  if (ventana) ventana.opener = null
  const respuesta = await accionMp.ejecutar(() => ok(api.POST('/paciente/estudios/{estudio_id}/mercadopago', {
    ...path.value, body: { cotizacion_token: mp.datos.value?.cotizacion_token },
  })))
  if (respuesta?.checkout_url) {
    mp.datos.value = respuesta
    if (ventana && !ventana.closed) ventana.location.href = respuesta.checkout_url
    else window.location.assign(respuesta.checkout_url)
    return
  }
  ventana?.close()
  await mp.recargar()
  if (mp.datos.value?.estado === 'acreditado') await estudio.recargar()
}

async function verificarMp(): Promise<void> {
  mensajeCancelacion.value = ''
  const respuesta = await accionMp.ejecutar(() => ok(api.POST('/paciente/estudios/{estudio_id}/mercadopago/verificar', path.value)))
  if (respuesta) {
    mp.datos.value = respuesta
    if (respuesta.estado === 'acreditado') await estudio.recargar()
  }
}

function alVolverFoco(): void {
  if (document.visibilityState === 'hidden') return
  if (!mpPendiente.value || accionMp.enCurso.value) return
  void verificarMp()
}

onMounted(() => {
  window.addEventListener('focus', alVolverFoco)
  document.addEventListener('visibilitychange', alVolverFoco)
})

onBeforeUnmount(() => {
  window.removeEventListener('focus', alVolverFoco)
  document.removeEventListener('visibilitychange', alVolverFoco)
})

async function cancelarMp(): Promise<void> {
  const intento = mp.datos.value?.intento_referencia
  if (!intento) return
  mensajeCancelacion.value = ''
  const respuesta = await accionMp.ejecutar(() => ok(api.POST('/paciente/estudios/{estudio_id}/mercadopago/cancelar', {
    ...path.value, body: { intento_referencia: intento },
  })))
  if (!respuesta) return
  mp.datos.value = respuesta
  if (respuesta.estado === 'acreditado') await estudio.recargar()
  else if (respuesta.estado === 'pendiente' && !respuesta.cancelacion_rechazada) {
    mensajeCancelacion.value = 'La cancelación sigue sin confirmarse. Usá Verificar estado para consultar si la orden se cerró.'
  }
  else if (respuesta.estado !== 'pendiente') mensajeCancelacion.value = 'Podés elegir otro medio de pago.'
}
</script>

<template>
  <section class="pagina">
    <div class="encabezado">
      <div>
        <h1>Presupuesto</h1>
      </div>
      <RouterLink :to="`/paciente/estudios/${id}`" class="boton">Volver al Estudio</RouterLink>
    </div>
    <Estado :cargando="estudio.cargando.value" :error="estudio.error.value">
      <p v-if="!p" class="tarjeta vacio">El Laboratorio todavía no emitió el Presupuesto de este Estudio.</p>
      <template v-else>
        <div class="tarjeta">
          <dl>
            <div class="dato"><dt>Genes a analizar</dt><dd>{{ p.cantidad_genes }}</dd></div>
            <div class="dato"><dt>Monto del Estudio</dt><dd class="monto">{{ usd(p.monto_base_usd) }}</dd></div>
            <div v-if="p.obra_social" class="dato"><dt>Cobertura {{ p.obra_social }}</dt><dd class="monto">{{ p.cobertura_pct }}% · {{ usd(p.monto_obra_social_usd) }}</dd></div>
            <div v-if="p.cupon_codigo" class="dato"><dt>Cupón {{ p.cupon_codigo }}</dt><dd class="monto">-{{ usd(p.descuento_cupon_usd) }}</dd></div>
            <div class="dato total"><dt>Total a tu cargo</dt><dd class="monto">{{ usd(p.monto_a_pagar_usd) }}</dd></div>
          </dl>
          <Alerta v-if="estudio.datos.value?.estado === 'PENDIENTE_AUTORIZACION'" tipo="info">
            Tu Obra Social está evaluando el Estudio. Cuando lo autorice te avisamos
            {{ p.modalidad === 'MIXTA' ? 'y vas a poder pagar la diferencia' : 'y vas a poder sacar Turno' }}.
          </Alerta>
          <Alerta v-if="p.pagado" tipo="exito">El Presupuesto ya está pagado.</Alerta>
        </div>

        <form v-if="admiteCupon" class="tarjeta formulario" @submit.prevent="aplicar">
          <h2>Aplicar Cupón</h2>
          <p v-if="misCupones?.length" class="suave">
            Tenés {{ misCupones.length }} Cupón{{ misCupones.length > 1 ? 'es' : '' }}:
            <button v-for="c in misCupones" :key="c.id" type="button" class="boton boton--chico" @click="codigo = c.codigo">
              {{ c.codigo }} ({{ c.descuento_pct }}%)
            </button>
          </p>
          <div class="grilla-2">
            <label class="campo"><span>Código</span><input v-model="codigo" placeholder="Código del Cupón" /></label>
            <label class="campo">
              <span>…o subí el PDF con el QR</span>
              <input type="file" accept="application/pdf" @change="pdf = ($event.target as HTMLInputElement).files?.[0] ?? null" />
            </label>
          </div>
          <Alerta v-if="cupon.error.value" tipo="error">{{ cupon.error.value }} El precio no cambió.</Alerta>
          <Alerta v-if="cupon.exito.value" tipo="exito">{{ cupon.exito.value }}</Alerta>
          <button class="boton" type="submit" :disabled="cupon.enCurso.value || (!codigo.trim() && !pdf)">Aplicar Cupón</button>
        </form>

        <Alerta v-if="mp.datos.value?.estado === 'acreditado'" tipo="exito">Pago de prueba acreditado por Mercado Pago.</Alerta>
        <div v-if="puedePagar || mpPendiente" class="tarjeta formulario">
          <h2>Pagar presupuesto</h2>
          <Alerta v-if="pago.error.value" tipo="error">{{ pago.error.value }}</Alerta>
          <Alerta v-if="accionMp.error.value" tipo="error">{{ accionMp.error.value }}</Alerta>
          <Alerta v-if="mensajeCancelacion" tipo="info">{{ mensajeCancelacion }}</Alerta>
          <div v-if="mp.error.value" class="fila">
            <Alerta tipo="error">{{ mp.error.value }}</Alerta>
            <button class="boton" type="button" @click="mp.recargar">Actualizar opciones</button>
          </div>
          <template v-if="mpPendiente">
            <Alerta v-if="mp.datos.value?.cancelacion_rechazada" tipo="error">
              Mercado Pago rechazó la cancelación y la orden sigue pendiente. Si ya generaste un comprobante y querés cambiar de medio, dejalo sin pagar. Usá Verificar estado o pedí ayuda al laboratorio.
            </Alerta>
            <Alerta v-else tipo="info">
              El pago con Mercado Pago sigue pendiente. Para cambiar de medio, primero cancelá la orden y verificá su estado.
            </Alerta>
            <p v-if="mp.datos.value?.cotizacion">{{ pesos.format(Number(mp.datos.value.cotizacion.monto_ars)) }}</p>
            <div class="fila">
              <template v-if="!mp.datos.value?.cancelacion_rechazada">
                <a
                  v-if="mp.datos.value?.checkout_url"
                  class="boton"
                  :href="mp.datos.value.checkout_url"
                  target="_blank"
                  rel="noopener noreferrer"
                >Retomar checkout</a>
                <button v-else class="boton" type="button" :disabled="accionMp.enCurso.value" @click="iniciarMp">Reintentar apertura</button>
              </template>
              <button class="boton" type="button" :disabled="accionMp.enCurso.value" @click="verificarMp">Verificar estado</button>
              <button v-if="mp.datos.value?.intento_referencia && !mp.datos.value.cancelacion_rechazada" class="boton" type="button" :disabled="accionMp.enCurso.value" @click="cancelarMp">
                Cancelar Mercado Pago y volver a las opciones de pago
              </button>
            </div>
            <template v-if="puedePagar && mp.datos.value?.intento_referencia">
              <button class="boton" type="button" @click="simulacionIntento = mp.datos.value?.intento_referencia ?? null">
                Probar efectivo simulado de {{ usd(p.monto_a_pagar_usd) }}
              </button>
              <small class="suave">Esta prueba de pantalla deja el estudio Por pagar.</small>
              <Alerta v-if="simulacionIntento === mp.datos.value.intento_referencia" tipo="info">
                Simulación de {{ usd(p.monto_a_pagar_usd) }} completada. El estudio sigue Por pagar hasta que se confirme un pago.
              </Alerta>
            </template>
          </template>
          <template v-else-if="puedePagar">
            <div class="fila">
              <button class="boton" type="button" :disabled="pago.enCurso.value || accionMp.enCurso.value || mp.cargando.value" @click="pagar">
                Simular pago en efectivo de {{ usd(p.monto_a_pagar_usd) }}
              </button>
              <button
                v-if="mp.datos.value?.estado === 'disponible' && mp.datos.value.cotizacion"
                class="boton boton--primario" type="button" :disabled="accionMp.enCurso.value || pago.enCurso.value || cupon.enCurso.value"
                @click="iniciarMp"
              >
                Pagar {{ pesos.format(Number(mp.datos.value.cotizacion.monto_ars)) }} con Mercado Pago (prueba)
              </button>
            </div>
            <small v-if="mp.datos.value?.cotizacion" class="suave">
              {{ mp.datos.value.cotizacion.fuente === 'respaldo' ? 'Cotización de respaldo para la prueba' : 'Dólar oficial vendedor' }}
              · {{ pesos.format(Number(mp.datos.value.cotizacion.ars_por_usd)) }} por USD.
              Las cuotas disponibles se eligen en Mercado Pago.
            </small>
            <small class="suave">Los pagos de esta pantalla son de prueba.</small>
          </template>
        </div>
      </template>
    </Estado>
  </section>
</template>

<style scoped>
.total dd { font-size: 1.15rem; }
</style>
