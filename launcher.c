#ifndef UNICODE
#define UNICODE
#endif
#define _UNICODE
#include <windows.h>
#include <wchar.h>

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR arguments, int show) {
    wchar_t root[32768], script[32768], system[32768], powershell[32768], command[32768];
    DWORD count = GetModuleFileNameW(NULL, root, 32768);
    if (!count || count >= 32768) return 1;
    wchar_t *slash = wcsrchr(root, L'\\');
    if (!slash) return 1;
    *slash = 0;
    if (swprintf(script, 32768, L"%ls\\bootstrap.ps1", root) < 0) return 1;
    if (GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(NULL, L"Please extract the whole FrameDock ZIP before launching.\nFrameDock.exe must stay with bootstrap.ps1 and the other files.", L"FrameDock", MB_OK | MB_ICONINFORMATION);
        return 1;
    }
    GetSystemDirectoryW(system, 32768);
    if (swprintf(powershell, 32768, L"%ls\\WindowsPowerShell\\v1.0\\powershell.exe", system) < 0) return 1;
    if (swprintf(command, 32768, L"\"%ls\" -NoProfile -ExecutionPolicy Bypass -File \"%ls\"", powershell, script) < 0) return 1;
    STARTUPINFOW startup = {0};
    PROCESS_INFORMATION process = {0};
    startup.cb = sizeof(startup);
    if (!CreateProcessW(powershell, command, NULL, NULL, FALSE, CREATE_NEW_CONSOLE, NULL, root, &startup, &process)) {
        MessageBoxW(NULL, L"Could not start Windows PowerShell. Try Start.bat in the extracted folder.", L"FrameDock", MB_OK | MB_ICONERROR);
        return 1;
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return 0;
}
