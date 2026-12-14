<script setup lang="ts">
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { MENSAJES } from '../composables/useBi'

withDefaults(
  defineProps<{
    titulo: string
    lectura?: string | null
    cargando?: boolean
    error?: string | null
    vacio?: boolean
    ancho?: boolean // ocupa las dos columnas
  }>(),
  { lectura: null, cargando: false, error: null, vacio: false, ancho: false },
)
</script>

<template>
  <Card :class="cn('gap-4', ancho && 'lg:col-span-2')">
    <CardHeader class="gap-1">
      <CardTitle class="text-base">{{ titulo }}</CardTitle>
      <CardDescription v-if="cargando" class="h-5"><Skeleton class="h-4 w-2/3" /></CardDescription>
      <CardDescription v-else-if="lectura && !error && !vacio" data-lectura>{{ lectura }}</CardDescription>
      <slot name="acciones" />
    </CardHeader>
    <CardContent>
      <Skeleton v-if="cargando" class="h-64 w-full" />
      <p v-else-if="error" class="text-muted-foreground py-12 text-center text-sm" role="alert">{{ error }}</p>
      <p v-else-if="vacio" class="text-muted-foreground py-12 text-center text-sm">{{ MENSAJES.vacio }}</p>
      <slot v-else />
    </CardContent>
  </Card>
</template>
