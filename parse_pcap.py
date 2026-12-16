import struct, sys

# USBPcap pcap -> HCI ACL -> L2CAP -> ATT 通知解析
# 用法: python parse_pcap.py <cap.pcap>

ATT_NOTIFY = 0x1B
ATT_INDICATE = 0x1D
ATT_WRITE_REQ = 0x12
ATT_WRITE_CMD = 0x52


def read_pcap(path):
    data = open(path, 'rb').read()
    magic = data[:4]
    if magic == b'\xd4\xc3\xb2\xa1':
        endian, nano = '<', False
    elif magic == b'\xa1\xb2\xc3\xd4':
        endian, nano = '>', False
    elif magic == b'\x4d\x3c\xb2\xa1':
        endian, nano = '<', True
    elif magic == b'\xa1\xb2\x3c\x4d':
        endian, nano = '>', True
    else:
        raise SystemExit('不是标准 pcap: %r' % magic)
    linktype = struct.unpack(endian + 'I', data[20:24])[0]
    off = 24
    pkts = []
    while off + 16 <= len(data):
        ts_sec, ts_usec, incl, orig = struct.unpack(endian + 'IIII', data[off:off + 16])
        off += 16
        pkts.append((ts_sec + ts_usec / 1e6, data[off:off + incl]))
        off += incl
    return linktype, pkts


def usbpcap_payload(pkt):
    # USBPcap 头 27 字节
    if len(pkt) < 27:
        return None
    header_len = struct.unpack('<H', pkt[0:2])[0]
    irp_id = struct.unpack('<Q', pkt[2:10])[0]
    status = struct.unpack('<I', pkt[10:14])[0]
    function = struct.unpack('<H', pkt[14:16])[0]
    info = pkt[16]
    bus = struct.unpack('<H', pkt[17:19])[0]
    device = struct.unpack('<H', pkt[19:21])[0]
    endpoint = pkt[21]
    transfer = pkt[22]
    data_len = struct.unpack('<I', pkt[23:27])[0]
    payload = pkt[header_len:]
    return dict(irp=irp_id, status=status, function=function, info=info, bus=bus,
                device=device, endpoint=endpoint, transfer=transfer,
                data_len=data_len, payload=payload)


def reassemble_hci(chunks):
    """把 bulk 分片拼成完整 HCI ACL 包"""
    buf = b''
    out = []
    for ts, chunk in chunks:
        buf += chunk
        while len(buf) >= 4:
            handle_flags, dlen = struct.unpack('<HH', buf[0:4])
            if len(buf) < 4 + dlen:
                break
            out.append((ts, handle_flags, buf[4:4 + dlen]))
            buf = buf[4 + dlen:]
    return out


def parse_att(payload):
    """L2CAP(4) + ATT"""
    if len(payload) < 5:
        return None
    l2len, cid = struct.unpack('<HH', payload[0:4])
    if cid != 0x0004:
        return None
    att = payload[4:4 + l2len]
    if not att:
        return None
    opcode = att[0]
    if opcode in (ATT_NOTIFY, ATT_INDICATE) and len(att) >= 3:
        handle = struct.unpack('<H', att[1:3])[0]
        return opcode, handle, att[3:]
    if opcode in (ATT_WRITE_REQ, ATT_WRITE_CMD) and len(att) >= 3:
        handle = struct.unpack('<H', att[1:3])[0]
        return opcode, handle, att[3:]
    return opcode, None, att[1:]


def main(path, EP):
    linktype, pkts = read_pcap(path)
    print('linktype=%d  包数=%d  端点=0x%02X' % (linktype, len(pkts), EP))
    ins = []
    for ts, p in pkts:
        u = usbpcap_payload(p)
        if not u or u['status'] != 0:
            continue
        if u['endpoint'] == EP and u['transfer'] == 3:      # bulk IN = HCI ACL 入站
            ins.append((ts, u['payload']))
    acl = reassemble_hci(ins)
    print('ACL 包=%d' % len(acl))
    seen = {}
    count = 0
    for ts, hf, data in acl:
        r = parse_att(data)
        if not r:
            continue
        op, handle, val = r
        key = (op, handle)
        seen[key] = seen.get(key, 0) + 1
        if count < 60:
            print('%.3f op=0x%02X handle=0x%04X len=%d %s' %
                  (ts, op, handle or 0, len(val), val[:48].hex(' ')))
            count += 1
    print('\n=== 按 (op, handle) 统计 ===')
    for (op, handle), n in sorted(seen.items(), key=lambda x: -x[1]):
        print('op=0x%02X handle=0x%04X 次数=%d' % (op, handle or 0, n))


if __name__ == '__main__':
    ep = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0x82
    main(sys.argv[1], ep)