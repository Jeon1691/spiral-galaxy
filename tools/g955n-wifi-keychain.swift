import Foundation
import Security
import Darwin

let productionService = "dev.spiralgalaxy.sm-g955n.lab-wifi.v1"
let account = "wifi-for-usb-restore"
func query(_ service: String) -> [String: Any] {
    [kSecClass as String: kSecClassGenericPassword,
     kSecAttrService as String: service,
     kSecAttrAccount as String: account]
}
func store(_ data: Data, service: String, replace: Bool) -> OSStatus {
    var q = query(service)
    if replace {
        let rc = SecItemUpdate(q as CFDictionary, [kSecValueData as String: data] as CFDictionary)
        if rc != errSecItemNotFound { return rc }
    }
    q[kSecValueData as String] = data
    return SecItemAdd(q as CFDictionary,nil)
}
func load(_ service: String) -> (OSStatus, Data?) {
    var q = query(service)
    q[kSecReturnData as String] = true
    q[kSecMatchLimit as String] = kSecMatchLimitOne
    var item: CFTypeRef?
    let rc = SecItemCopyMatching(q as CFDictionary, &item)
    return (rc,item as? Data)
}
func valid(_ data: Data) -> Bool {
    guard data.count <= 130, let text = String(data: data,encoding:.ascii) else { return false }
    return text.range(of: "\\A(?:[0-9a-f]{2}){1,32}\\n[0-9a-f]{64}\\n\\z",options:.regularExpression) != nil
}
func check(_ status: OSStatus) {
    if status == errSecSuccess { return }
    if status == errSecItemNotFound { fputs("No saved S8+ Wi-Fi entry in Keychain.\n",stderr); exit(44) }
    fputs("macOS Keychain operation failed (\(status)).\n",stderr); exit(1)
}
guard CommandLine.arguments.count == 2 else { exit(64) }
switch CommandLine.arguments[1] {
case "save":
    guard isatty(STDIN_FILENO) == 0 else { exit(64) }
    let data = FileHandle.standardInput.readData(ofLength: 131)
    guard valid(data) else { exit(65) }
    check(store(data,service:productionService,replace:true))
    print("S8_WIFI_KEYCHAIN_SAVED")
case "restore":
    var info = stat()
    guard fstat(STDOUT_FILENO,&info) == 0, info.st_mode & S_IFMT == S_IFIFO else { exit(64) }
    let (status,data) = load(productionService)
    check(status)
    guard let data, valid(data) else { exit(65) }
    FileHandle.standardOutput.write(data)
case "present":
    let rc = SecItemCopyMatching(query(productionService) as CFDictionary,nil)
    check(rc)
    print("S8_WIFI_KEYCHAIN_ENTRY_PRESENT")
case "selftest":
    let service=productionService+".selftest."+UUID().uuidString
    let data=Data(("74657374\n"+String(repeating:"00",count:32)+"\n").utf8)
    guard valid(data), !valid(Data("password".utf8)) else { exit(65) }
    check(store(data,service:service,replace:false))
    let (status,result)=load(service)
    let cleanup=SecItemDelete(query(service) as CFDictionary)
    check(cleanup); check(status)
    guard result==data else { exit(65) }
    let absent=SecItemCopyMatching(query(service) as CFDictionary,nil)
    guard absent==errSecItemNotFound else { exit(65) }
    print("S8_WIFI_KEYCHAIN_ROUNDTRIP_AND_CLEANUP_OK")
default: exit(64)
}
