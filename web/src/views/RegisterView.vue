<script setup lang="ts">
import AuthLayout from '@/components/auth/AuthLayout.vue'
</script>

<template>
  <AuthLayout
    mode="register"
    title-key="auth.register"
    tagline-key="app.tagline"
    card-title-key="auth.submitRegister"
    submit-key="auth.submitRegister"
    switch-key="auth.switchToLogin"
    switch-to="/login"
    guest-back
  />
</template>
