package fi.hummapp.android.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.PlayCircle
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import fi.hummapp.android.data.model.ApprovedClip
import fi.hummapp.android.data.repository.HummRepository
import kotlinx.coroutines.launch
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

private val HELSINKI: ZoneId = ZoneId.of("Europe/Helsinki")
private val CLIP_TIME: DateTimeFormatter = DateTimeFormatter.ofPattern("d.M.yyyy 'klo' HH.mm")

/** Palvelimen UTC-aika ("2026-12-01T08:05:00") Suomen aikana. */
private fun localClipTime(utc: String): String = try {
    LocalDateTime.parse(utc.take(19)).atOffset(ZoneOffset.UTC).atZoneSameInstant(HELSINKI).format(CLIP_TIME)
} catch (e: Exception) {
    utc.take(16).replace("T", " ")
}

/**
 * Videot-välilehti: tarkastuksessa hyväksytyt videoleikkeet uusimmasta alkaen.
 * Suodatus hevosen mukaan; leikkeen napautus avaa sen soittimeen.
 */
@Composable
fun ApprovedVideosScreen(
    repository: HummRepository,
    onOpenVideo: (Int) -> Unit
) {
    var clips by remember { mutableStateOf<List<ApprovedClip>>(emptyList()) }
    var isLoading by remember { mutableStateOf(true) }
    var errorMessage by remember { mutableStateOf<String?>(null) }
    var selectedHorse by rememberSaveable { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    fun load() {
        isLoading = true
        errorMessage = null
        scope.launch {
            repository.getApprovedClips()
                .onSuccess { clips = it }
                .onFailure { errorMessage = it.localizedMessage ?: "Videoiden haku epäonnistui" }
            isLoading = false
        }
    }

    LaunchedEffect(Unit) { load() }

    val horseNames = remember(clips) { clips.mapNotNull { it.horseName }.distinct().sorted() }
    val shown = remember(clips, selectedHorse) {
        if (selectedHorse == null) clips else clips.filter { it.horseName == selectedHorse }
    }

    Column(modifier = Modifier.fillMaxSize().padding(horizontal = 16.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(top = 16.dp, bottom = 4.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text("Hyväksytyt videot", fontSize = 22.sp, fontWeight = FontWeight.Bold)
                Text(
                    text = if (isLoading) "Haetaan…" else "${shown.size} ${if (shown.size == 1) "video" else "videota"}, uusin ensin",
                    fontSize = 13.sp,
                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.7f)
                )
            }
            IconButton(onClick = { load() }, enabled = !isLoading) {
                Icon(Icons.Default.Refresh, contentDescription = "Päivitä")
            }
        }

        if (horseNames.size > 1) {
            LazyRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                contentPadding = PaddingValues(vertical = 8.dp)
            ) {
                item {
                    FilterChip(
                        selected = selectedHorse == null,
                        onClick = { selectedHorse = null },
                        label = { Text("Kaikki") }
                    )
                }
                items(horseNames) { name ->
                    FilterChip(
                        selected = selectedHorse == name,
                        onClick = { selectedHorse = if (selectedHorse == name) null else name },
                        label = { Text(name) }
                    )
                }
            }
        }

        when {
            isLoading && clips.isEmpty() -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }
            errorMessage != null && clips.isEmpty() -> EmptyVideos(
                title = "Videoita ei saatu haettua",
                text = errorMessage!!,
                actionLabel = "Yritä uudelleen",
                onAction = { load() }
            )
            shown.isEmpty() -> EmptyVideos(
                title = "Hyväksyttyjä videoita ei vielä ole",
                text = "Kun merkitset leikkeen onnistuneeksi Leimaukset-välilehdellä, se tallentuu tähän."
            )
            else -> LazyColumn(
                verticalArrangement = Arrangement.spacedBy(10.dp),
                contentPadding = PaddingValues(top = 4.dp, bottom = 16.dp)
            ) {
                items(shown, key = { it.id }) { clip ->
                    ApprovedClipRow(clip = clip, onClick = { onOpenVideo(clip.id) })
                }
            }
        }
    }
}

@Composable
private fun ApprovedClipRow(clip: ApprovedClip, onClick: () -> Unit) {
    Card(
        modifier = Modifier.fillMaxWidth().clickable(onClick = onClick),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().heightIn(min = 64.dp).padding(horizontal = 14.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Icon(
                Icons.Default.PlayCircle,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier.size(36.dp)
            )
            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(clip.horseName ?: "Tuntematon hevonen", fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
                Text(
                    text = "${localClipTime(clip.recordedAt)} · ${clip.location ?: "kuvausalue-1"}",
                    fontSize = 13.sp,
                    color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.7f)
                )
                if (clip.isMock) {
                    Text("TESTIVIDEO", fontSize = 12.sp, fontWeight = FontWeight.Bold, color = MaterialTheme.colorScheme.error)
                }
            }
            Icon(Icons.Default.ChevronRight, contentDescription = "Avaa video")
        }
    }
}

@Composable
private fun EmptyVideos(title: String, text: String, actionLabel: String? = null, onAction: (() -> Unit)? = null) {
    Column(
        modifier = Modifier.fillMaxWidth().padding(top = 48.dp, start = 16.dp, end = 16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp)
    ) {
        Text(title, fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
        Text(text, fontSize = 13.sp, color = MaterialTheme.colorScheme.onSurface.copy(alpha = 0.7f))
        if (actionLabel != null && onAction != null) {
            OutlinedButton(onClick = onAction) { Text(actionLabel) }
        }
    }
}
