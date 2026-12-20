import AppKit

// Abstract geometric clutch: toothed ring, hexagon hub, diamond accent. Same grid at every size.
let directory = URL(fileURLWithPath: CommandLine.arguments[1])
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = points * scale
        let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                      bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                      colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0)!
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)
        NSGraphicsContext.current?.cgContext.scaleBy(x: CGFloat(pixels) / 100, y: CGFloat(pixels) / 100)
        let plate = NSBezierPath(roundedRect: NSRect(x: 8, y: 8, width: 84, height: 84), xRadius: 20, yRadius: 20)
        let navy = NSColor(srgbRed: 0.025, green: 0.09, blue: 0.19, alpha: 1)
        let teal = NSColor(srgbRed: 0.035, green: 0.43, blue: 0.46, alpha: 1)
        NSGradient(starting: navy, ending: teal)!.draw(in: plate, angle: 65)
        let ctx = NSGraphicsContext.current!.cgContext
        let white = NSColor.white.withAlphaComponent(0.95)
        // Twelve clutch teeth around the ring.
        white.setFill()
        for i in 0..<12 {
            NSGraphicsContext.saveGraphicsState()
            ctx.translateBy(x: 50, y: 50)
            ctx.rotate(by: CGFloat(i) * .pi / 6)
            NSBezierPath(roundedRect: NSRect(x: -4.5, y: 23, width: 9, height: 14), xRadius: 4, yRadius: 4).fill()
            NSGraphicsContext.restoreGraphicsState()
        }
        // Ring.
        let ring = NSBezierPath(ovalIn: NSRect(x: 29, y: 29, width: 42, height: 42))
        ring.lineWidth = 8
        white.setStroke()
        ring.stroke()
        // Hexagon hub with a navy centre bore.
        let hub = NSBezierPath()
        for i in 0..<6 {
            let a = CGFloat(i) * .pi / 3
            let p = NSPoint(x: 50 + 10.5 * cos(a), y: 50 + 10.5 * sin(a))
            if i == 0 { hub.move(to: p) } else { hub.line(to: p) }
        }
        hub.close()
        NSColor(srgbRed: 0.51, green: 1, blue: 0.69, alpha: 1).setFill()
        hub.fill()
        navy.setFill()
        NSBezierPath(ovalIn: NSRect(x: 46.5, y: 46.5, width: 7, height: 7)).fill()
        // Diamond accent, top right.
        NSGraphicsContext.saveGraphicsState()
        ctx.translateBy(x: 73, y: 73)
        ctx.rotate(by: .pi / 4)
        let diamond = NSBezierPath(rect: NSRect(x: -6, y: -6, width: 12, height: 12))
        diamond.lineWidth = 4
        NSColor.white.withAlphaComponent(0.85).setStroke()
        diamond.stroke()
        NSGraphicsContext.restoreGraphicsState()
        NSGraphicsContext.restoreGraphicsState()
        let suffix = scale == 1 ? "" : "@2x"
        let name = "icon_\(points)x\(points)\(suffix).png"
        try bitmap.representation(using: .png, properties: [:])!.write(to: directory.appendingPathComponent(name))
    }
}
