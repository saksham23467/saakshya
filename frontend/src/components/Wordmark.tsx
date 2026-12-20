/** The portal name for the brand bar: "Saakshya" with the desk it serves beneath it. */
export function Wordmark({ size = 'base' }: { size?: 'base' | 'lg' }) {
  return (
    <span className="inline-flex flex-col leading-none">
      <span className={`font-heading text-white ${size === 'lg' ? 'text-2xl' : 'text-[1.05rem]'}`}>
        Saakshya{' '}
        <span lang="hi" className={`font-normal text-sage ${size === 'lg' ? 'text-base' : 'text-xs'}`}>
          साक्ष्य
        </span>
      </span>
      <span className={`mt-1 tracking-wide text-sage uppercase ${size === 'lg' ? 'text-xs' : 'text-[10px]'}`}>
        Treasury · IPO appraisal
      </span>
    </span>
  )
}
