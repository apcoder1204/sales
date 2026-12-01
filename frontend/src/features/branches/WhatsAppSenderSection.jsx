import React, { useCallback, useEffect, useRef, useState } from 'react'
import { RefreshCw, Smartphone } from 'lucide-react'
import Badge from '@components/ui/Badge'
import Button from '@components/ui/Button'
import Input from '@components/ui/Input'
import Modal from '@components/ui/Modal'
import { whatsappService } from '@services/whatsappService'
import { useToast } from '@hooks/useToast'
import { resolveApiErrorMessage } from '@utils/apiError'
import SW from '@constants/sw'

const STATUS_COLOR = { ready: 'green', initializing: 'yellow', qr_ready: 'yellow' }

/**
 * The phone that sends the reports (the WhatsApp account the server's
 * gateway is linked to). Admins see it and can reconnect it; only the
 * superadmin can link a different number. The server refuses both on demo.
 */
export default function WhatsAppSenderSection({ onChange }) {
  const toast = useToast()
  const [sender, setSender] = useState(null)
  const [busy, setBusy] = useState(false)
  const [linkOpen, setLinkOpen] = useState(false)

  const load = useCallback(async () => {
    try {
      setSender(await whatsappService.getSender())
    } catch {
      setSender(null)
    }
  }, [])

  useEffect(() => { load() }, [load])

  if (!sender) return null
  const W = SW.whatsapp

  const reconnect = async () => {
    setBusy(true)
    try {
      const s = await whatsappService.reconnectSender()
      setSender(s)
      if (s.status === 'ready') toast.success(W.imeunganishwaUpya)
      onChange?.()
    } catch (err) {
      toast.error(resolveApiErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-6 pt-4 border-t border-border space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <Smartphone size={16} className="text-text-secondary" />
        <span className="text-sm text-text-secondary">{W.nambaYaKutuma}:</span>
        <span className="font-semibold">{sender.phone ? `+${sender.phone}` : W.hakunaNambaYaKutuma}</span>
        {sender.name && <span className="text-xs text-text-muted">({sender.name})</span>}
        <Badge color={STATUS_COLOR[sender.status] || 'red'}>{W.haliYaKutuma[sender.status] || sender.status}</Badge>
      </div>
      <p className="text-xs text-text-muted">{W.inajiunganisha}</p>
      <div className="flex flex-wrap gap-2">
        {sender.can_reconnect && sender.status !== 'ready' && (
          <Button size="sm" variant="secondary" leftIcon={<RefreshCw size={14} />} loading={busy} onClick={reconnect}>
            {W.unganishaUpya}
          </Button>
        )}
        {sender.can_change && (
          <Button size="sm" variant="ghost" onClick={() => setLinkOpen(true)}>{W.badilishaNambaYaKutuma}</Button>
        )}
      </div>
      <LinkSenderModal
        open={linkOpen}
        onClose={() => { setLinkOpen(false); load(); onChange?.() }}
        onLinked={(s) => { setSender(s); onChange?.() }}
      />
    </div>
  )
}

function LinkSenderModal({ open, onClose, onLinked }) {
  const W = SW.whatsapp
  const toast = useToast()
  const [number, setNumber] = useState('')
  const [pairing, setPairing] = useState(null) // { pairing_code, phone }
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const timer = useRef(null)

  useEffect(() => {
    if (open) {
      setNumber('')
      setPairing(null)
      setError(null)
    }
    return () => clearInterval(timer.current)
  }, [open])

  // While a code is on screen, check every 3 s whether the new phone is linked.
  useEffect(() => {
    clearInterval(timer.current)
    if (!pairing) return undefined
    timer.current = setInterval(async () => {
      try {
        const s = await whatsappService.getSender()
        if (s.status === 'ready' && s.phone === pairing.phone) {
          clearInterval(timer.current)
          onLinked(s)
          toast.success(`${W.nambaImeunganishwa}: +${s.phone}`)
          onClose()
        }
      } catch { /* keep waiting */ }
    }, 3000)
    return () => clearInterval(timer.current)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pairing])

  const requestCode = async (value) => {
    setBusy(true)
    setError(null)
    try {
      setPairing(await whatsappService.linkSender(value))
    } catch (err) {
      setError(resolveApiErrorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={W.badilishaNambaYaKutuma}
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose}>{pairing ? SW.risiti.funga : SW.common.ghairi}</Button>
          {pairing ? (
            <Button variant="secondary" loading={busy} onClick={() => requestCode(pairing.phone)}>{W.msimboMpya}</Button>
          ) : (
            <Button variant="danger" loading={busy} disabled={!number.trim()} onClick={() => requestCode(number)}>{W.pataMsimbo}</Button>
          )}
        </>
      }
    >
      {!pairing ? (
        <div className="space-y-3">
          <p className="text-sm text-accent-red">{W.onyoKubadilisha}</p>
          <Input
            label={W.nambaMpya}
            value={number}
            onChange={(e) => setNumber(e.target.value)}
            placeholder="0712 345 678"
            hint={W.mfanoNamba}
            inputMode="tel"
          />
          {error && <p className="text-sm text-accent-red">{error}</p>}
        </div>
      ) : (
        <div className="space-y-3 text-center">
          <p className="text-sm text-text-secondary">{W.msimbo} (+{pairing.phone})</p>
          <p className="text-3xl font-mono font-bold tracking-widest">
            {pairing.pairing_code.slice(0, 4)}-{pairing.pairing_code.slice(4)}
          </p>
          <p className="text-sm text-left">{W.hatua}</p>
          <p className="text-xs text-text-muted text-left">{W.msimboUnaisha}</p>
          <p className="text-sm text-text-secondary">{W.inasubiriSimu}</p>
          {error && <p className="text-sm text-accent-red">{error}</p>}
        </div>
      )}
    </Modal>
  )
}
