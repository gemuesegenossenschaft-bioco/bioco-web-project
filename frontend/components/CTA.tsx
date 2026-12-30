'use client'

import { useRouter } from 'next/navigation'
import { Button, buttonClassName } from '@/components/ui/Button'
import { safeDocumentHref, safeSitePath } from '@/lib/safeHref'

interface CTAProps {
  text: string
  href: string
  variant?: 'primary' | 'secondary'
  onClick?: () => void
  navigation?: 'client' | 'document'
}

function scrollToElement(id: string) {
  const element = document.getElementById(id)
  if (element) {
    const offsetPosition = element.getBoundingClientRect().top + window.pageYOffset - 100
    window.scrollTo({ top: offsetPosition, behavior: 'smooth' })
  }
}

export function CTA({ text, href, variant = 'primary', onClick, navigation = 'client' }: CTAProps) {
  const router = useRouter()
  // Callers cast CMS strings unchecked; anything but 'primary' renders as secondary.
  const buttonVariant = variant === 'primary' ? 'primary' : 'secondary'
  // Document/external links stay native anchors: Button as="a" renders a Next <Link>.
  const className = buttonClassName({ variant: buttonVariant, organic: true })
  const normalizedHref = href.trim()
  const schemeProbe = normalizedHref.replace(/[\u0000-\u0020]+/g, '')

  const isFile = /\.(pdf|doc|docx|xls|xlsx|zip)$/i.test(normalizedHref)
  const explicitScheme = schemeProbe.match(/^([a-z][a-z0-9+.-]*):/i)?.[1]?.toLowerCase()
  const isExternal = explicitScheme === 'http' || explicitScheme === 'https'
  const isAllowedProtocolLink = explicitScheme === 'mailto' || explicitScheme === 'tel'
  const isUnsafeProtocolLink = Boolean(explicitScheme && !['http', 'https', 'mailto', 'tel'].includes(explicitScheme))
  const documentHref = safeDocumentHref(href)
  const isAnchor = href.startsWith('#') && !/[\s\u0000-\u001f\u007f\\]/u.test(href)
  const isUnsafeInternalPath = !explicitScheme && !isAnchor && !safeSitePath(href)

  if (isUnsafeProtocolLink || isUnsafeInternalPath || ((navigation === 'document' || isExternal || isAllowedProtocolLink) && !documentHref)) {
    return <Button type="button" variant={buttonVariant} organic disabled>{text}</Button>
  }

  if (isAllowedProtocolLink || navigation === 'document') {
    return <a className={className} href={documentHref} onClick={onClick}>{text}</a>
  }

  if (isExternal) {
    return <a className={className} href={documentHref} target="_blank" rel="noopener noreferrer" onClick={onClick}>{text}</a>
  }

  const handleClick = (e: React.MouseEvent<HTMLButtonElement>) => {
    e.preventDefault()
    if (onClick) {
      onClick()
    }

    if (isFile) {
      window.open(normalizedHref, '_blank', 'noopener,noreferrer')
      return
    }

    if (isAnchor) {
      scrollToElement(normalizedHref.substring(1))
      return
    }

    router.push(normalizedHref)
    setTimeout(() => {
      window.scrollTo({ top: 0, behavior: 'smooth' })
    }, 100)
  }
  
  return (
    <Button
      type="button"
      variant={buttonVariant}
      organic
      onClick={handleClick}
    >
      {text}
    </Button>
  )
}
